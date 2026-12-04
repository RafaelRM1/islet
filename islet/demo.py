"""Sample sessions, sent the same way the real hooks send theirs."""
import json
import socket
import threading

from . import paths


def send(agent, payload, wait=False):
    body = json.dumps(payload).encode()
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(paths.socket_path()))
        s.sendall(json.dumps({"agent": agent, "wait": wait, "size": len(body)}).encode() + b"\n" + body)
        out = b""
        while chunk := s.recv(65536):
            out += chunk
        return out


def hook(agent, sid, event, cwd, wait=False, **fields):
    return send(agent, {"session_id": sid, "hook_event_name": event, "cwd": cwd, **fields}, wait)


def run():
    try:
        hook("claude", "demo-1", "UserPromptSubmit", "/home/demo/api-server", prompt="Clean up the failing migration and re-run the tests")
    except OSError:
        raise SystemExit("Islet is not running. Start it first.")
    hook("codex", "demo-2", "UserPromptSubmit", "/home/demo/storefront", prompt="Why is checkout slow?")
    hook("codex", "demo-2", "PreToolUse", "/home/demo/storefront", tool_name="Bash", tool_input={"command": "npm run test -- checkout"})
    hook("claude", "demo-3", "UserPromptSubmit", "/home/demo/notes", prompt="Draft the release notes")
    hook("claude", "demo-3", "Stop", "/home/demo/notes", last_assistant_message="The release notes are in CHANGELOG.md. I grouped the 14 changes by feature.")
    send("opencode", {"kind": "prompt", "session": "demo-4", "cwd": "/home/demo/infra", "text": "Move the bucket to the new region"})
    send("opencode", {"kind": "message", "session": "demo-4", "cwd": "/home/demo/infra", "text": "The bucket has 40 GB of old logs. Should I copy those too, or leave them behind?"})
    send("opencode", {"kind": "finished", "session": "demo-4", "cwd": "/home/demo/infra"})
    hook("codex", "demo-5", "UserPromptSubmit", "/home/demo/ml-jobs", prompt="Retry the nightly job")
    hook("codex", "demo-5", "PostModelRequest", "/home/demo/ml-jobs", status="failed", error="Rate limit reached. Try again in 12 minutes.")

    def ask():
        out = hook("claude", "demo-1", "PermissionRequest", "/home/demo/api-server", wait=True, tool_name="Bash", tool_input={
            "command": "psql \"$DATABASE_URL\" -c 'DROP TABLE IF EXISTS orders_backup_2023;' \\\n  && rm -rf ./migrations/tmp \\\n  && npm run migrate && npm test -- --runInBand",
            "description": "Drop the stale backup table and re-run migrations"})
        print("Answer sent to the agent:", out.decode() or "(none: handed back to the terminal)")

    t = threading.Thread(target=ask)
    t.start()
    print("Sample sessions sent. Answer the request on the island or your phone.")
    t.join()
    for agent, sid in (("claude", "demo-1"), ("codex", "demo-2"), ("claude", "demo-3"), ("codex", "demo-5")):
        hook(agent, sid, "SessionEnd", "/home/demo")
    send("opencode", {"kind": "ended", "session": "demo-4"})
