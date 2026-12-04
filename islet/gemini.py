"""A conversation with Gemini on the island, through Google's official API and the user's own key.

https://aistudio.google.com/api-reference/interactions-api, in its stateless form: Google is asked
not to store the conversation, which lives in memory here and is gone when Islet closes. Nothing
is sent until the user saves a key and writes something.
"""
import json
import threading
import urllib.error
import urllib.request

from . import paths, secret

API = "https://generativelanguage.googleapis.com/v1beta"
KEY_PAGE = "https://aistudio.google.com/apikey"
REVISION = "2026-05-20"
STYLE = "You are answering in a small desktop window. Be brief, use the user's language, and write plain text without Markdown."
MAX_TEXT, MAX_TURNS, TIMEOUT = 20_000, 30, 90
ERRORS = {
    401: "Google did not accept the key. Create a new one or paste it again.",
    402: "This Google project has run out of credit.",
    403: "Google refused this key. It may be blocked, or not allowed to use the Gemini API.",
    404: "Google does not know this model. Islet may need an update.",
    429: "You reached the limit of your Gemini plan. Try again later.",
}


class Problem(Exception):
    """Something to tell the user. Never contains the key."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # the key must not follow to another address


_open = urllib.request.build_opener(_NoRedirect).open


def _call(key, path, body=None):
    request = urllib.request.Request(f"{API}/{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"x-goog-api-key": key, "Content-Type": "application/json", "Api-Revision": REVISION, "User-Agent": "islet"})
    try:
        with _open(request, timeout=TIMEOUT) as r:
            data = json.loads(r.read(8_000_000))
    except urllib.error.HTTPError as e:
        try:
            error = json.loads(e.read(100_000)).get("error") or {}
        except (ValueError, AttributeError, OSError):
            error = {}
        code = str(error.get("code", "")) if isinstance(error, dict) else ""
        # Older parts of the API call a bad key a bad request.
        if e.code == 400 and "api key" in str(error).lower():
            raise Problem(ERRORS[401]) from None
        if code in ("safety", "prohibited_content", "blocklist", "spii", "recitation", "language", "content_blocked"):
            raise Problem("Gemini declined to answer this. Try putting it another way.") from None
        raise Problem(ERRORS.get(e.code) or f"Gemini is not answering right now (error {e.code}). Try again.") from None
    except (OSError, ValueError):
        raise Problem("Could not reach Google. Check your connection and try again.") from None
    if not isinstance(data, dict):
        raise Problem("Gemini sent an answer Islet does not understand.")
    return data


def answer_text(steps):
    """What the model said, without its thinking."""
    out = []
    for step in steps:
        if isinstance(step, dict) and step.get("type") == "model_output":
            for block in step.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "text":
                    out.append(str(block.get("text") or ""))
    return "".join(out).strip()


class Gemini:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()
        self.listeners = []
        self.path = paths.CONFIG / "gemini.key"
        self.turns = []         # [(what the page shows, steps exactly as the API wants them back)]
        self.busy = False
        self.error = None
        self.chat = 0           # changes when the user starts over, so a late answer is dropped

    def state(self):
        with self.lock:
            return {"key": self.path.exists(), "busy": self.busy, "error": self.error, "turns": [shown for shown, _ in self.turns]}

    def _changed(self):
        for fn in list(self.listeners):
            fn()

    def save_key(self, key):
        """Try the key and keep it, encrypted where the system can. Returns what went wrong, or None."""
        key = key.strip()
        if not 20 <= len(key) <= 300 or not key.isascii() or not key.isprintable() or " " in key:
            return "That does not look like a Gemini API key."
        try:
            _call(key, "models?pageSize=1")
        except Problem as e:
            return str(e)
        paths.private_dir(self.path.parent)
        paths.write_private(self.path, secret.protect(key.encode()))
        self._changed()
        return None

    def forget_key(self):
        self.path.unlink(missing_ok=True)
        self.start_over()

    def start_over(self):
        with self.lock:
            self.chat += 1
            self.turns, self.busy, self.error = [], False, None
        self._changed()

    def ask(self, text):
        """Send the user's message and wait for the answer. Call it from a thread of its own."""
        text = text.strip()
        with self.lock:
            if self.busy or not 0 < len(text) <= MAX_TEXT:
                return
            chat = self.chat
            step = {"type": "user_input", "content": [{"type": "text", "text": text}]}
            self.turns.append(({"from": "you", "text": text}, [step]))
            self.busy, self.error = True, None
            steps = [s for _, turn in self.turns for s in turn]
        self._changed()
        shown = error = None
        try:
            key = secret.reveal(self.path.read_bytes()).decode()
            data = _call(key, "interactions", {"model": self.config.get("gemini")["model"], "store": False, "system_instruction": STYLE, "input": steps})
            got = data.get("steps") if isinstance(data.get("steps"), list) else []
            said = answer_text(got)
            if not said:
                raise Problem("Gemini gave no answer. Try putting it another way.")
            # The steps go back unchanged next time: they carry signatures the API checks.
            shown = ({"from": "gemini", "text": said + (" […]" if data.get("status") == "incomplete" else "")}, got)
        except Problem as e:
            error = str(e)
        except (OSError, ValueError):
            error = "Islet could not read the saved key. Paste it again."
        with self.lock:
            if chat != self.chat:
                return
            self.busy, self.error = False, error
            if shown:
                self.turns.append(shown)
                self.turns = self.turns[-2 * MAX_TURNS:]  # whole pairs, so it starts with the user
            else:
                self.turns.pop()  # the page puts the text back in the box
        self._changed()
