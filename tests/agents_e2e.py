"""Drive the real Claude Code and Codex binaries against a fake model on localhost.

No account, tokens or agent settings of yours are used: each agent gets a throwaway home.
Run: python3 tests/agents_e2e.py [claude] [codex]

On Windows only Claude Code is driven: Codex needs a real terminal, which this test makes with a
Linux pseudo-terminal. Set ISLET_CLAUDE if claude.exe is not on the PATH.
"""
import json
import os
import select
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox  # noqa: E402

TMP = sandbox.create("islet-e2e-")
from islet import hub as hubmod, install  # noqa: E402

install.HOOK = sandbox.HOOK
COMMAND = "touch made-by-agent && echo finished-{}"
LOG = []


class Model(BaseHTTPRequestHandler):
    """Asks for one shell command, then says it is done."""
    def log_message(self, *a): pass

    def do_GET(self):
        self.send_response(404); self.end_headers()

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Content-Encoding"):
            self.send_response(415); self.end_headers(); return
        body = json.loads(raw or b"{}")
        LOG.append((self.path, body))
        path = self.path.split("?")[0]
        if path.endswith("/messages"):
            events = self.claude(body)
        elif path.endswith("/responses"):
            events = self.codex(body)
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for e in events:
            self.wfile.write(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode())

    def talk(self, body):
        """Turn 1: a text. Woken by a message from Islet: a question with options. Answered: repeat both."""
        seen = json.dumps(body.get("messages", []), ensure_ascii=False)
        usage = {"input_tokens": 1, "output_tokens": 1}
        tools = {t.get("name") for t in body.get("tools", [])}
        if "ISLET-SAYS" in seen and "tool_result" not in seen and "AskUserQuestion" in tools:
            block, stop = {"type": "tool_use", "id": "toolu_q", "name": "AskUserQuestion", "input": {}}, "tool_use"
            delta = {"type": "input_json_delta", "partial_json": json.dumps({"questions": [{"question": "Which one?", "header": "Pick", "multiSelect": False, "options": [
                {"label": "Red", "description": "r"}, {"label": "Blue", "description": "b"}]}]})}
        else:
            text = "Heard you." + (" Answer arrived." if "Blue" in seen.split("tool_result")[-1] and "tool_result" in seen else "") if "ISLET-SAYS" in seen else "Ready."
            block, stop, delta = {"type": "text", "text": ""}, "end_turn", {"type": "text_delta", "text": text}
        return [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": body.get("model"), "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}},
                {"type": "content_block_start", "index": 0, "content_block": block}, {"type": "content_block_delta", "index": 0, "delta": delta},
                {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage}, {"type": "message_stop"}]

    def claude(self, body):
        if "TALK-TEST" in json.dumps(body.get("messages", [])):
            return self.talk(body)
        used = "tool_result" in json.dumps(body.get("messages", []))
        tools = {t.get("name") for t in body.get("tools", [])}
        if "Bash" in tools and not used:
            block, delta = {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}}, {"type": "input_json_delta", "partial_json": json.dumps({"command": COMMAND.format("claude"), "description": "Make a file"})}
            stop = "tool_use"
        else:
            block, delta, stop = {"type": "text", "text": ""}, {"type": "text_delta", "text": "The file is there."}, "end_turn"
        usage = {"input_tokens": 1, "output_tokens": 1}
        return [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": body.get("model"), "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage}},
                {"type": "content_block_start", "index": 0, "content_block": block}, {"type": "content_block_delta", "index": 0, "delta": delta},
                {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage}, {"type": "message_stop"}]

    def codex(self, body):
        text = json.dumps(body.get("input", []))
        tools = {t.get("name"): t for t in body.get("tools", [])}
        if "call_output" not in text:
            args = {"sandbox_permissions": "require_escalated", "justification": "Make a file"}
            name = next((n for n in ("exec_command", "shell_command", "shell") if n in tools), "exec_command")
            args["cmd" if name == "exec_command" else "command"] = COMMAND.format("codex") if name != "shell" else ["bash", "-lc", COMMAND.format("codex")]
            item = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": name, "arguments": json.dumps(args)}
        else:
            item = {"type": "message", "id": "m_1", "role": "assistant", "content": [{"type": "output_text", "text": "The file is there."}]}
        usage = {"input_tokens": 1, "input_tokens_details": None, "output_tokens": 1, "output_tokens_details": None, "total_tokens": 2}
        return [{"type": "response.created", "response": {"id": "r1"}}, {"type": "response.output_item.done", "item": item},
                {"type": "response.completed", "response": {"id": "r1", "usage": usage}}]


def wait_for(check, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if v := check():
            return v
        time.sleep(0.05)
    return None


def run(hub, agent, argv, env, cwd, decision, keys=()):
    """Start the agent in a pseudo-terminal, answer its request from Islet, return what happened."""
    screen = bytearray()
    stop = threading.Event()
    if sandbox.WINDOWS:
        p = subprocess.Popen(argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=lambda: [screen.extend(line) for line in p.stdout], daemon=True).start()
        return watch(hub, agent, cwd, decision, screen, p.pid, lambda: (p.kill(), p.wait()))
    import pty
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(cwd)
        os.execvpe(argv[0], argv, env)

    def pump():
        while not stop.is_set():
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    return
                screen.extend(chunk)
                if b"\x1b[6n" in chunk:
                    os.write(fd, b"\x1b[1;1R")
    threading.Thread(target=pump, daemon=True).start()
    import fcntl, struct, termios
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
    for delay, key in keys:
        time.sleep(delay)
        os.write(fd, key)

    def end():
        stop.set()
        try:
            os.kill(pid, 15)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)
    return watch(hub, agent, cwd, decision, screen, pid, end)


def watch(hub, agent, cwd, decision, screen, pid, end):
    states = []
    hub.store.listeners.append(lambda: states.extend(s["state"] for s in hub.store.snapshot()["sessions"] if s["id"].startswith(agent) and (not states or states[-1] != s["state"])))
    r = wait_for(lambda: hub.store.snapshot()["requests"])
    result = {"request": r and r[0], "file_before": (cwd / "made-by-agent").exists()}
    if r:
        time.sleep(1)
        result["prompt_visible_meanwhile"] = b"Do you want" in screen or b"Would you like" in screen
        result["process"] = next(s.proc for s in hub.store.sessions.values() if s.agent == agent)
        result["decided"] = hub.decide(r[0]["id"], decision, "e2e")
        wait_for(lambda: any(s.agent == agent and s.state in ("finished", "waiting", "error", "idle") for s in hub.store.sessions.values()), 20)
        result["session"] = next(s for s in hub.store.snapshot()["sessions"] if s["id"].startswith(agent))
    result["file_after"] = (cwd / "made-by-agent").exists()
    result["states"] = states
    result["pid"] = pid
    end()
    (TMP / f"{agent}.screen").write_bytes(screen)
    result["screen"] = bytes(screen[-1500:])
    return result


def conversation(hub, base, url):
    """An idle Claude Code session is woken by a message from Islet, then asks a question answered there."""
    hub.store.sessions.clear()
    home = TMP / "claude-talk"
    cwd = home / "demo-project"
    cwd.mkdir(parents=True)
    (home / "cfg").mkdir()
    (home / "cfg/settings.json").write_text(json.dumps(install.with_hooks({}, "claude")))
    env = {**base, "HOME": str(home), "USERPROFILE": str(home), "CLAUDE_CONFIG_DIR": str(home / "cfg"), "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "fake",
           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    # The mode apps use: the session stays open between turns.
    p = subprocess.Popen([os.environ.get("ISLET_CLAUDE") or shutil.which("claude"), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                          "--permission-prompt-tool", "stdio"], env=env, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = []
    threading.Thread(target=lambda: [out.append(line.decode(errors="replace")) for line in p.stdout], daemon=True).start()
    session = lambda: next(iter(hub.store.snapshot()["sessions"]), {})  # noqa: E731
    steps = []
    try:
        p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": "TALK-TEST"}}).encode() + b"\n")
        p.stdin.flush()
        steps.append(("goes idle and listens", bool(wait_for(lambda: session().get("canReply") and session()["message"] == "Ready."))))
        steps.append(("takes the message", hub.reply(session().get("id"), "ISLET-SAYS hello") is None))
        r = wait_for(lambda: next((r for r in hub.store.snapshot()["requests"] if r.get("questions")), None), 25)
        steps.append(("wakes and asks", bool(r)))
        if r:
            steps.append(("takes the answer", hub.decide(r["id"], "answer", "e2e", [{"picked": [1], "text": ""}])))
            steps.append(("goes on with it", bool(wait_for(lambda: session().get("message") == "Heard you. Answer arrived.", 25))))
        steps.append(("listens again", bool(wait_for(lambda: session().get("canReply"), 10))))
    finally:
        p.kill()
        p.wait()
    ok = all(done for _, done in steps)
    print(f"{'PASS' if ok else 'FAIL'}  claude talk   {steps}")
    if not ok:
        print("".join(out)[-3000:], session())
    return ok


def main():
    which = sys.argv[1:] or (["claude"] if sandbox.WINDOWS else ["claude", "codex"])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    hub = hubmod.Hub()
    hub.intake.start()
    failed = False
    base = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC", "OPENAI", "CODEX"))}
    base["TERM"] = "xterm-256color"
    for agent in which:
        for decision in ("allow", "deny"):
            hub.store.sessions.clear()
            home = TMP / f"{agent}-{decision}"
            cwd = home / "demo-project"
            cwd.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", cwd], check=True)
            if agent == "claude":
                (home / "cfg").mkdir()
                (home / "cfg/settings.json").write_text(json.dumps(install.with_hooks({}, "claude")))
                env = {**base, "HOME": str(home), "USERPROFILE": str(home), "CLAUDE_CONFIG_DIR": str(home / "cfg"), "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "fake",
                       "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
                argv, keys = [os.environ.get("ISLET_CLAUDE") or shutil.which("claude"), "-p", "make the file", "--permission-mode", "default"], ()
            else:
                (home / "codex").mkdir()
                (home / "codex/hooks.json").write_text(json.dumps(install.with_hooks({}, "codex")))
                (home / "codex/config.toml").write_text(
                    f'model = "gpt-5-codex"\nmodel_provider = "fake"\napproval_policy = "on-request"\nsandbox_mode = "workspace-write"\n'
                    f'[model_providers.fake]\nname = "fake"\nbase_url = "{url}/v1"\nwire_api = "responses"\n'
                    f'[projects."{cwd}"]\ntrust_level = "trusted"\n')
                env = {**base, "CODEX_HOME": str(home / "codex")}
                # This flag stands in for trusting the hooks once with /hooks.
                argv, keys = [shutil.which("codex"), "--dangerously-bypass-hook-trust", "make the file"], ()
            r = run(hub, agent, argv, env, cwd, decision, keys)
            s = r.get("session") or {}
            ok = bool(r["request"]) and r["request"]["sections"][0]["text"] == COMMAND.format(agent) and not r["file_before"] \
                and r["file_after"] == (decision == "allow") and s.get("project") == "demo-project" and s.get("state") == "finished"
            failed |= not ok
            print(f"{'PASS' if ok else 'FAIL'}  {agent:7}{decision:6} states={r['states']} file_created={r['file_after']} message={s.get('message')!r} "
                  f"agent_pid_found={r.get('process') and r['process'][0] == r['pid']} own_prompt_shown={r.get('prompt_visible_meanwhile')}")
            if not ok:
                print(r["screen"].decode(errors="replace"), [p for p, _ in LOG][-6:], r["request"])
    if "claude" in which:
        failed |= not conversation(hub, base, url)
    hub.intake.stop()
    shutil.rmtree(TMP, ignore_errors=True)
    return failed


if __name__ == "__main__":
    sys.exit(main())
