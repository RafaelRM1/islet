"""In-memory truth about sessions and pending permission requests."""
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .describe import visible

STATES = ("permission", "waiting", "error", "working", "finished", "idle")
KEEP_ENDED = 120          # seconds a closed session stays listed
KEEP_QUIET = 12 * 3600    # seconds without any event before a session is dropped


def project_name(cwd):
    """Name of the repository `cwd` belongs to, or of the folder itself."""
    path = Path(cwd)
    for p in (path, *path.parents):
        git = p / ".git"
        try:
            if git.is_dir():
                return p.name
            if git.is_file():  # linked worktree: gitdir: /repo/.git/worktrees/name
                target = Path(git.read_text(encoding="utf-8", errors="replace").partition("gitdir:")[2].strip())
                if target.parent.name == "worktrees" and target.parent.parent.name == ".git":
                    return target.parent.parent.parent.name
                return p.name
        except OSError:
            break
    return path.name or str(path)


def clip(text, limit=1200):
    text = visible((text or "").strip())[0]
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def valid_answers(questions, answers):
    """One answer per question: options that exist, text, or both where several are allowed."""
    if not isinstance(answers, list) or len(answers) != len(questions):
        return False
    for q, a in zip(questions, answers):
        picked, text = (a.get("picked"), a.get("text", "")) if isinstance(a, dict) else (None, "")
        if not isinstance(picked, list) or not isinstance(text, str) or len(text) > 2000:
            return False
        if any(type(i) is not int or not 0 <= i < len(q["options"]) for i in picked) or len(set(picked)) != len(picked):
            return False
        n = len(picked) + bool(text.strip())
        if n == 0 or (n > 1 and not q["multi"]):
            return False
    return True


@dataclass
class Session:
    key: str
    agent: str
    cwd: str
    project: str
    state: str = "idle"
    message: str = ""
    prompt: str = ""
    activity: str = ""
    started: float = field(default_factory=time.time)
    turn_started: float = None
    turn_ended: float = None
    updated: float = field(default_factory=time.time)
    ended: float = None
    proc: tuple = None        # (pid, start time) of the agent process
    transcript: str = None
    reply: object = None      # Reply, while the agent can take a message from here

    def public(self):
        return {"id": self.key, "agent": self.agent, "project": visible(self.project)[0], "cwd": visible(self.cwd)[0],
                "state": self.state, "message": self.message, "prompt": self.prompt, "activity": self.activity,
                "started": self.started, "turnStarted": self.turn_started, "turnEnded": self.turn_ended,
                "updated": self.updated, "ended": self.ended, "canReply": self.reply is not None}


class Reply:
    """An idle agent waiting for the user's next message."""

    def __init__(self):
        self.text = None
        self.done = threading.Event()


@dataclass
class Request:
    id: str
    session: str
    agent: str
    project: str
    cwd: str
    tool: str
    card: dict
    created: float
    expires: float
    waiters: int = 0
    decision: str = None      # allow | deny | answer | terminal | gone
    answers: list = None      # for a question: [{"picked": [option numbers], "text": ""}]
    done: threading.Event = field(default_factory=threading.Event)

    def public(self):
        return {"id": self.id, "session": self.session, "agent": self.agent, "project": visible(self.project)[0],
                "cwd": visible(self.cwd)[0], "tool": visible(self.tool)[0], "created": self.created,
                "expires": self.expires, **self.card}


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.sessions = {}
        self.requests = {}
        self.listeners = []

    # -- change notification ------------------------------------------------
    def changed(self):
        for fn in list(self.listeners):
            fn()

    def snapshot(self):
        with self.lock:
            order = {s: i for i, s in enumerate(STATES)}
            sessions = sorted(self.sessions.values(), key=lambda s: (s.ended is not None, order[s.state], -s.updated))
            requests = sorted(self.requests.values(), key=lambda r: r.created)
            return {"sessions": [s.public() for s in sessions], "requests": [r.public() for r in requests]}

    # -- sessions -----------------------------------------------------------
    def session(self, agent, sid, cwd=None, proc=None):
        key = f"{agent}:{sid}"
        with self.lock:
            s = self.sessions.get(key)
            if s is None:
                cwd = cwd or "/"
                s = self.sessions[key] = Session(key, agent, cwd, project_name(cwd))
            s.updated = time.time()
            s.ended = None
            if proc:
                s.proc = proc
            return s

    def update(self, s, state=None, **fields):
        """Apply a state change. Leaving or entering a turn starts or stops its clock."""
        now = time.time()
        with self.lock:
            # A pending request outranks whatever else the session reports meanwhile.
            pending = any(r.session == s.key for r in self.requests.values())
            if state == "working" and pending:
                state = None
            if state:
                running = ("working", "permission", "waiting")
                if state in running and (s.turn_started is None or s.turn_ended is not None):
                    s.turn_started, s.turn_ended = now, None
                if state not in running and s.turn_started and s.turn_ended is None:
                    s.turn_ended = now
                s.state = state
            for k, v in fields.items():
                setattr(s, k, clip(v, 8000 if k == "message" else 1200) if k in ("message", "prompt", "activity") else v)
        self.changed()

    def new_turn(self, s, prompt=None):
        with self.lock:
            s.turn_started, s.turn_ended = time.time(), None
        self.drop_requests(s.key)
        self.close_reply(s)
        self.update(s, "working", activity="", **({"prompt": prompt} if prompt else {}))

    def end_session(self, s):
        self.drop_requests(s.key)
        self.close_reply(s)
        with self.lock:
            s.ended = s.ended or time.time()
            if s.state in ("working", "permission", "waiting"):
                self.update(s, "idle", activity="")
        self.changed()

    def dismiss(self, key):
        with self.lock:
            if any(r.session == key for r in self.requests.values()):
                return False
            gone = self.sessions.pop(key, None)
        self.changed()
        return gone is not None

    def prune(self, alive):
        now, changed = time.time(), False
        with self.lock:
            for s in list(self.sessions.values()):
                if s.ended is None and s.proc and not alive(s.proc):
                    self.end_session(s)
                if (s.ended and now - s.ended > KEEP_ENDED) or now - s.updated > KEEP_QUIET:
                    del self.sessions[s.key]
                    changed = True
        if changed:
            self.changed()

    # -- the user's next message --------------------------------------------
    def open_reply(self, s):
        with self.lock:
            self.close_reply(s)
            r = s.reply = Reply()
        self.changed()
        return r

    def close_reply(self, s, only=None):
        """Let a waiting agent go without a message."""
        with self.lock:
            r = s.reply
            if r is None or (only and r is not only):
                return
            s.reply = None
            r.done.set()
        self.changed()

    def send_reply(self, key, text):
        with self.lock:
            s = self.sessions.get(key)
            if s is None or s.reply is None:
                return False
            s.reply.text = text
            self.new_turn(s, text)  # also lets the waiting agent go
        return True

    # -- permission requests ------------------------------------------------
    def open_request(self, s, tool, card, hold, rid=None):
        """Register a request; the same `rid` from a second reporter joins the first."""
        now = time.time()
        with self.lock:
            rid = rid or secrets.token_urlsafe(12)
            r = self.requests.get(rid)
            if r is None:
                r = Request(rid, s.key, s.agent, s.project, s.cwd, tool, card, now, now + hold)
                self.requests[rid] = r
            r.waiters += 1
            self.update(s, "waiting" if "questions" in card else "permission", activity=card["title"])
        return r

    def decide(self, rid, decision, answers=None):
        """Record the user's answer. False if the request was already settled."""
        if decision not in ("allow", "deny", "terminal", "answer"):
            return False
        with self.lock:
            r = self.requests.get(rid)
            if r is None or r.decision or (decision == "allow" and r.card["tooLarge"]):
                return False
            # A question needs an answer, and nothing else can take one.
            if "questions" in r.card:
                if decision in ("allow", "deny") or (decision == "answer" and not valid_answers(r.card["questions"], answers)):
                    return False
                r.answers = answers
            elif decision == "answer":
                return False
            self._settle(r, decision)
        self.changed()
        return True

    def _settle(self, r, decision):
        r.decision = decision
        self.requests.pop(r.id, None)
        s = self.sessions.get(r.session)
        if s and not any(o.session == r.session for o in self.requests.values()):
            if decision == "terminal":
                self.update(s, "waiting" if "questions" in r.card else "permission", activity="Answer in the terminal")
            elif s.state == "permission" or (s.state == "waiting" and "questions" in r.card):
                self.update(s, "working", activity="Permission denied" if decision == "deny" else s.activity)
        r.done.set()

    def leave_request(self, r):
        """A reporter hung up: the user answered in the agent itself."""
        with self.lock:
            r.waiters -= 1
            if r.waiters <= 0 and not r.decision:
                self._settle(r, "gone")
        self.changed()

    def drop_requests(self, key):
        with self.lock:
            for r in [r for r in self.requests.values() if r.session == key]:
                self._settle(r, "gone")
