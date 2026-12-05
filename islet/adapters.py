"""Translate each agent's official hook/plugin events into store updates.

Claude Code  https://code.claude.com/docs/en/hooks
Codex        https://developers.openai.com/codex/hooks
OpenCode     https://opencode.ai/docs/build/plugins/server (hooks/opencode-islet.js normalises V1 and V2)
"""
import json
import time

from .describe import activity, describe, visible

# These ask the user for content, not for a yes/no. A bare "allow" cannot answer them.
# Claude Code's questions can be answered here with their options; plans cannot.
ASKS_USER = {"AskUserQuestion", "ExitPlanMode"}
# Claude Code also starts turns by itself, with a note in the user's place.
NOT_TYPED = ("<agent-message", "<task-notification", "<system-reminder", "<cross-session-message")
BACKGROUND_AGENTS = {"subagent", "workflow", "teammate"}


def text_of(value):
    return value if isinstance(value, str) else ""


def asks_question(message):
    return message.rstrip().rstrip("*_`)\"'”").endswith("?")


class Ask:
    """Returned by an adapter when the agent is blocked on a permission decision."""

    def __init__(self, session, tool, data, encode, rid=None, card=None):
        self.session, self.tool, self.encode, self.rid = session, tool, encode, rid
        self.card = card or describe(tool, data)


def hook_decision(decision):
    """PermissionRequest output shared by Claude Code and Codex. Empty = no decision."""
    if decision == "allow":
        body = {"behavior": "allow"}
    elif decision == "deny":
        body = {"behavior": "deny", "message": "The user denied this request."}
    else:
        return b""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": body}}).encode()


def question_card(data):
    """Card for Claude Code's AskUserQuestion, or None if its input is not what we know."""
    try:
        questions = [{"question": visible(q["question"])[0], "multi": bool(q.get("multiSelect")),
                      "options": [{"label": visible(o["label"])[0], "description": visible(o.get("description") or "")[0]} for o in q["options"]]}
                     for q in data["questions"]]
        if not questions or len({q["question"] for q in data["questions"]}) != len(questions):
            return None
    except (TypeError, KeyError, AttributeError):
        return None
    return {"title": "Has a question for you", "note": None, "sections": [], "hidden": 0, "tooLarge": False, "partial": False, "questions": questions}


def question_decision(data):
    """Encoder for an answered question: https://code.claude.com/docs/en/hooks (AskUserQuestion)."""
    def encode(decision, answers=None):
        if decision != "answer":
            return b""
        chosen = {}
        for q, a in zip(data["questions"], answers):
            labels = [q["options"][i]["label"] for i in sorted(a["picked"])]
            chosen[q["question"]] = ", ".join(labels + ([a["text"].strip()] if a.get("text", "").strip() else []))
        body = {"behavior": "allow", "updatedInput": {**data, "answers": chosen}}
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": body}}).encode()
    return encode


def next_message(store, agent, p, proc):
    """The session whose agent went idle and can take the user's next message."""
    if agent != "claude" or p.get("hook_event_name") != "Stop" or not isinstance(p.get("session_id"), str):
        return None
    return store.session(agent, p["session_id"], p.get("cwd"), proc)


def message_text(text):
    """How a message typed in Islet reaches Claude Code, which shows it to Claude as a hook's note."""
    return f"The user answered you from Islet, the app they use to follow this session. Treat this as their next message:\n\n{text}".encode()


def finish(store, s, message):
    store.drop_requests(s.key)
    store.update(s, "waiting" if asks_question(message) else "finished", activity="",
                 turn_ended=time.time(), **({"message": message} if message else {}))


def hook_event(store, agent, p, proc):
    event, sid = p.get("hook_event_name"), p.get("session_id")
    if not event or not isinstance(sid, str):
        return None
    if event == "SessionEnd":
        key = f"{agent}:{sid}"
        if key in store.sessions:
            store.end_session(store.sessions[key])
        return None
    s = store.session(agent, sid, p.get("cwd"), proc)
    s.transcript = p.get("transcript_path") or s.transcript
    tool, data = text_of(p.get("tool_name")), p.get("tool_input")
    # Work a background subagent does after the main turn ended is not a new turn.
    background = bool(p.get("agent_id")) and s.state in ("finished", "waiting", "idle", "error")

    if event == "SessionStart":
        if p.get("source") != "compact":
            store.update(s, "idle", activity="")
    elif event == "UserPromptSubmit":
        prompt = text_of(p.get("prompt"))
        store.new_turn(s, None if prompt.lstrip().startswith(NOT_TYPED) else prompt)
    elif event == "PermissionRequest":
        if tool in ASKS_USER:
            waiting_for_answer(store, s, tool, data)
            card = question_card(data) if agent == "claude" and tool == "AskUserQuestion" else None
            return Ask(s, tool, data, question_decision(data), card=card) if card else None
        return Ask(s, tool, data, hook_decision)
    elif event == "PreToolUse":
        if tool in ASKS_USER:
            waiting_for_answer(store, s, tool, data)
        elif not background:
            store.update(s, "working", activity=activity(tool, data))
    elif event in ("PostToolUse", "PostToolUseFailure", "PreModelRequest"):
        if not background:
            store.update(s, "working")
    elif event == "PostModelRequest":
        if p.get("status") == "failed" and not p.get("agent_id"):
            store.update(s, "error", message=text_of(p.get("error")) or "The model request failed", activity="")
    elif event == "Notification":
        kind = p.get("notification_type")
        if kind in ("elicitation_dialog", "elicitation_url_dialog", "agent_needs_input"):
            store.update(s, "waiting", activity=text_of(p.get("message")))
        elif kind == "permission_prompt" and s.state == "working":
            # A prompt that has no PermissionRequest hook, such as sandbox network access.
            store.update(s, "permission", activity="Answer in the terminal")
        elif kind == "idle_prompt" and s.state in ("working", "permission"):
            store.drop_requests(s.key)
            store.update(s, "idle", activity="Interrupted")
    elif event == "Stop":
        running = [t for t in p.get("background_tasks") or [] if t.get("type") in BACKGROUND_AGENTS]
        if running:
            n = len(running)
            store.update(s, "working", activity=f"{n} background agent{'s' if n > 1 else ''} running",
                         message=text_of(p.get("last_assistant_message")))
        else:
            finish(store, s, text_of(p.get("last_assistant_message")))
    elif event == "StopFailure":
        store.drop_requests(s.key)
        detail = text_of(p.get("last_assistant_message")) or text_of(p.get("error_details")) or text_of(p.get("error"))
        store.update(s, "error", message=detail or "The turn ended with an error", activity="")
    elif event == "Interrupt":
        store.drop_requests(s.key)
        store.update(s, "idle", activity="Interrupted")
    return None


def waiting_for_answer(store, s, tool, data):
    text = "Plan ready for your review"
    if tool == "AskUserQuestion":
        questions = (data or {}).get("questions") if isinstance(data, dict) else None
        text = text_of(questions[0].get("question")) if questions else "Has a question for you"
    store.update(s, "waiting", message=text, activity="Answer in the terminal")


def opencode_event(store, p, proc):
    """Events already normalised by the plugin: {kind, session, cwd, ...}."""
    kind, sid = p.get("kind"), p.get("session")
    if not isinstance(sid, str):
        return None
    if kind == "ended":
        s = store.sessions.get(f"opencode:{sid}")
        if s:
            store.end_session(s)
        return None
    s = store.session("opencode", sid, p.get("cwd"), proc)
    text = text_of(p.get("text"))
    if kind == "prompt":
        store.new_turn(s, text)
    elif kind == "working":
        # A busy signal after a finished turn means a new one began.
        if s.state in ("finished", "idle", "error") or (s.state == "waiting" and s.turn_ended):
            store.new_turn(s)
        else:
            store.update(s, "working")
    elif kind == "tool":
        store.update(s, "working", activity=activity(text_of(p.get("tool")), p.get("input")))
    elif kind == "message":
        store.update(s, message=text)
    elif kind == "waiting":
        store.update(s, "waiting", message=text or "Has a question for you", activity="Answer in the terminal")
    elif kind == "finished":
        # OpenCode also goes idle after an error or an interrupt; keep those visible.
        if s.state in ("working", "permission", "waiting") and not s.turn_ended:
            finish(store, s, text or s.message)
    elif kind == "interrupted":
        store.drop_requests(s.key)
        store.update(s, "idle", activity="Interrupted")
    elif kind == "error":
        store.drop_requests(s.key)
        store.update(s, "error", message=text or "The turn ended with an error", activity="")
    elif kind == "permission":
        return Ask(s, text_of(p.get("tool")) or "tool", p.get("input"),
                   lambda d: json.dumps({"decision": d}).encode() if d in ("allow", "deny") else b"",
                   rid="oc-" + visible(text_of(p.get("request")))[0] if p.get("request") else None)
    return None


def handle(store, agent, payload, proc):
    if agent in ("claude", "codex"):
        return hook_event(store, agent, payload, proc)
    if agent == "opencode":
        return opencode_event(store, payload, proc)
    return None
