"""Run with: python3 -m unittest discover tests"""
import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="islet-", dir=f"/run/user/{os.getuid()}"))
os.environ.update(ISLET_SOCKET=str(TMP / "s"), XDG_CONFIG_HOME=str(TMP / "cfg"), XDG_STATE_HOME=str(TMP / "state"), XDG_DATA_HOME=str(TMP / "data"))

from islet import adapters, certs, demo, describe, hub as hubmod, install, network, pairing, store, system, web  # noqa: E402


def tearDownModule():
    shutil.rmtree(TMP)


def until(check, seconds=4):
    end = time.time() + seconds
    while time.time() < end:
        if value := check():
            return value
        time.sleep(0.02)
    raise AssertionError("timed out")


class Describe(unittest.TestCase):
    def test_nothing_is_left_out(self):
        card = describe.describe("Bash", {"command": "ls\nrm -rf x", "description": "List", "dangerouslyDisableSandbox": True, "run_in_background": False})
        self.assertEqual([s["label"] for s in card["sections"]], ["Command", "dangerouslyDisableSandbox", "run in background"])
        self.assertEqual(card["sections"][0]["text"], "ls\nrm -rf x")
        self.assertEqual(card["note"], "List")

    def test_description_of_other_tools_is_input(self):
        card = describe.describe("mcp__tracker__create_issue", {"description": "body"})
        self.assertEqual(card["sections"][0]["text"], "body")
        self.assertIsNone(card["note"])

    def test_hidden_characters_are_spelled_out(self):
        card = describe.describe("Bash", {"command": "echo ok ‮\r\x1b[2K​rm"})
        self.assertEqual(card["sections"][0]["text"], "echo ok ⟨U+202E⟩⟨U+000D⟩⟨U+001B⟩[2K⟨U+200B⟩rm")
        self.assertEqual(card["hidden"], 4)
        self.assertEqual(describe.visible("ação → ok")[1], 0)

    def test_pattern_only_shell_request_is_flagged(self):
        self.assertTrue(describe.describe("shell", {"resources": ["git *"]})["partial"])
        self.assertFalse(describe.describe("shell", {"command": "git push", "resources": ["git *"]})["partial"])


class Events(unittest.TestCase):
    def setUp(self):
        self.store = store.Store()

    def send(self, event, agent="claude", **f):
        return adapters.handle(self.store, agent, {"session_id": "a", "cwd": "/tmp/proj", "hook_event_name": event, **f}, None)

    def s(self):
        return self.store.snapshot()["sessions"][0]

    def test_turn(self):
        self.send("SessionStart", source="startup")
        self.assertEqual(self.s()["state"], "idle")
        self.send("UserPromptSubmit", prompt="do it")
        self.send("PreToolUse", tool_name="Bash", tool_input={"command": "npm test"})
        self.assertEqual((self.s()["state"], self.s()["activity"], self.s()["project"]), ("working", "Running npm test", "proj"))
        self.send("Stop", last_assistant_message="All done.")
        s = self.s()
        self.assertEqual((s["state"], s["message"]), ("finished", "All done."))
        self.assertIsNotNone(s["turnEnded"])
        self.send("PostToolUse", tool_name="Bash", agent_id="background")
        self.assertEqual(self.s()["state"], "finished")

    def test_question_means_waiting(self):
        self.send("UserPromptSubmit", prompt="x")
        self.send("Stop", last_assistant_message="Which one do you want?**")
        self.assertEqual(self.s()["state"], "waiting")
        self.assertIsNotNone(self.s()["turnEnded"])
        self.send("UserPromptSubmit", prompt="the first")
        self.assertIsNone(self.send("PermissionRequest", tool_name="AskUserQuestion", tool_input={"questions": [{"question": "A or B?"}]}))
        self.assertEqual((self.s()["state"], self.s()["message"]), ("waiting", "A or B?"))

    def test_background_agents_keep_it_working(self):
        self.send("UserPromptSubmit", prompt="x")
        self.send("Stop", last_assistant_message="Started.", background_tasks=[{"type": "subagent"}, {"type": "shell"}])
        self.assertEqual((self.s()["state"], self.s()["activity"]), ("working", "1 background agent running"))

    def test_errors(self):
        self.send("UserPromptSubmit", prompt="x")
        self.send("StopFailure", error="rate_limit", last_assistant_message="API Error: Rate limit reached")
        self.assertEqual((self.s()["state"], self.s()["message"]), ("error", "API Error: Rate limit reached"))

    def test_codex_error_and_retry(self):
        self.send("UserPromptSubmit", "codex", prompt="x")
        self.send("PostModelRequest", "codex", status="failed", error="stream lost")
        self.assertEqual(self.s()["state"], "error")
        self.send("PreToolUse", "codex", tool_name="Bash", tool_input={"command": "ls"})
        self.assertEqual(self.s()["state"], "working")
        self.send("Interrupt", "codex")
        self.assertEqual((self.s()["state"], self.s()["activity"]), ("idle", "Interrupted"))

    def test_opencode(self):
        def oc(kind, **f):
            return adapters.handle(self.store, "opencode", {"kind": kind, "session": "o", "cwd": "/tmp/oc", **f}, None)
        oc("prompt", text="hi")
        oc("message", text="Done it.")
        oc("finished")
        self.assertEqual((self.s()["state"], self.s()["message"]), ("finished", "Done it."))
        oc("working")
        oc("error", text="no credit")
        oc("finished")
        self.assertEqual(self.s()["state"], "error")
        a = oc("permission", request="per_1", tool="shell", input={"command": "ls"})
        self.assertEqual(json.loads(a.encode("allow")), {"decision": "allow"})
        self.assertEqual(a.encode("terminal"), b"")

    def test_pending_request_outranks_other_activity(self):
        self.send("UserPromptSubmit", prompt="x")
        ask = self.send("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})
        r = self.store.open_request(ask.session, ask.tool, ask.card, 60)
        self.send("PostToolUse", tool_name="Read", tool_input={})
        self.assertEqual(self.s()["state"], "permission")
        self.assertTrue(self.store.decide(r.id, "deny"))
        self.assertFalse(self.store.decide(r.id, "allow"), "first answer stands")
        self.assertEqual(r.decision, "deny")

    def test_two_reporters_share_one_request(self):
        ask = self.send("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})
        a = self.store.open_request(ask.session, "Bash", ask.card, 60, "oc-1")
        b = self.store.open_request(ask.session, "Bash", ask.card, 60, "oc-1")
        self.assertIs(a, b)
        self.store.leave_request(a)
        self.assertIsNone(a.decision)
        self.store.leave_request(b)
        self.assertEqual(a.decision, "gone")

    def test_project_of_worktree(self):
        repo = TMP / "main-repo"
        (repo / ".git/worktrees/x").mkdir(parents=True)
        tree = TMP / "x"
        (tree / "sub").mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {repo}/.git/worktrees/x\n")
        self.assertEqual(store.project_name(str(tree / "sub")), "main-repo")

    def test_interrupted_transcript(self):
        f = TMP / "t.jsonl"
        line = lambda kind, text: json.dumps({"type": kind, "message": {"content": [{"type": "text", "text": text}]}}) + "\n"
        f.write_text(line("assistant", "hm") + line("user", "[Request interrupted by user for tool use]") + '{"type":"summary"}\n')
        self.assertTrue(hubmod.interrupted(str(f), 0))
        f.write_text(line("user", "[Request interrupted by user]") + line("assistant", "back"))
        self.assertFalse(hubmod.interrupted(str(f), 0))


class Live(unittest.TestCase):
    """The real hook script, socket and phone server."""

    @classmethod
    def setUpClass(cls):
        cls.hub = hubmod.Hub()
        cls.hub.intake.start()
        cls.server = web.PhoneServer(cls.hub, {"iface": "lo", "ip": "127.0.0.1", "mode": "tunnel"}, 18737)
        cls.server.start()
        cls.token = cls.pair()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.hub.intake.stop()

    @classmethod
    def request(cls, method, path, body=None, token=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", 18737, timeout=5)
        h = {"Origin": "http://127.0.0.1:18737", "Content-Type": "application/json"} if method == "POST" else {}
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        if token:
            h["Cookie"] = f"islet={token}"
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        out = r.status, r.read(), r.headers
        c.close()
        return out

    @classmethod
    def pair(cls):
        code, _ = cls.hub.pairing.new_code()
        status, _, headers = cls.request("POST", "/api/pair", {"code": f"{code[:4]}-{code[4:].lower()}", "name": "Test"})
        assert status == 200
        cookie = headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        return cookie.split(";")[0].partition("=")[2]

    def hook(self, agent="claude", **payload):
        p = subprocess.Popen([str(ROOT / "islet/hooks/islet-hook.py"), agent], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdin.write(json.dumps({"cwd": "/tmp/p", **payload}).encode())
        p.stdin.close()
        return p

    def ask(self, agent="claude", sid="live", command="git push --force"):
        p = self.hook(agent, session_id=sid, hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": command})
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close(), p.stderr.close()))
        r = until(lambda: next((r for r in self.hub.store.snapshot()["requests"] if r["session"] == f"{agent}:{sid}"), None))
        return p, r

    def test_allow_and_deny_from_phone(self):
        for decision in ("allow", "deny"):
            for agent in ("claude", "codex"):
                p, r = self.ask(agent)
                self.assertEqual(r["sections"][0]["text"], "git push --force")
                self.assertEqual(self.request("POST", "/api/decide", {"id": r["id"], "decision": decision}, self.token)[0], 200)
                self.assertEqual(p.wait(5), 0)
                out = json.loads(p.stdout.read())["hookSpecificOutput"]
                self.assertEqual((out["hookEventName"], out["decision"]["behavior"]), ("PermissionRequest", decision))
                self.assertEqual(self.request("POST", "/api/decide", {"id": r["id"], "decision": "allow"}, self.token)[0], 409)

    def test_terminal_prints_nothing(self):
        p, r = self.ask()
        self.hub.decide(r["id"], "terminal", "test")
        self.assertEqual((p.wait(5), p.stdout.read()), (0, b""))

    def test_answered_in_the_agent(self):
        p, r = self.ask(sid="gone")
        p.kill()
        until(lambda: r["id"] not in self.hub.store.requests)

    def test_expiry_hands_back(self):
        p, r = self.ask(sid="old")
        self.hub.store.requests[r["id"]].expires = 0
        self.assertEqual((p.wait(5), p.stdout.read()), (0, b""))

    def test_islet_not_running(self):
        r = subprocess.run([str(ROOT / "islet/hooks/islet-hook.py"), "claude"], input=b'{"hook_event_name":"PermissionRequest"}',
                           capture_output=True, env={**os.environ, "ISLET_SOCKET": "/nonexistent"}, timeout=5)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))

    def test_junk_on_the_socket(self):
        for junk in (b"hello\n", b'{"agent":"claude","size":-1}\n', b'{"agent":"claude","size":2}\n[]', b'{"agent":"claude","size":900}\n{}'):
            s = socket.socket(socket.AF_UNIX)
            s.connect(os.environ["ISLET_SOCKET"])
            s.sendall(junk)
            s.shutdown(socket.SHUT_WR)
            self.assertEqual(s.recv(10), b"")
            s.close()

    def test_socket_cannot_answer(self):
        p, r = self.ask(sid="self")
        demo.send("claude", {"id": r["id"], "decision": "allow", "hook_event_name": "Decide", "session_id": "self"})
        self.assertIn(r["id"], self.hub.store.requests)
        self.hub.decide(r["id"], "deny", "test")

    def test_phone_is_locked_down(self):
        p, r = self.ask(sid="lock")
        body = {"id": r["id"], "decision": "allow"}
        self.assertEqual(self.request("POST", "/api/decide", body)[0], 401)
        self.assertEqual(self.request("POST", "/api/decide", body, "wrong")[0], 401)
        self.assertEqual(self.request("POST", "/api/decide", body, self.token, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/decide", body, self.token, Content_Type="text/plain")[0], 415)
        self.assertEqual(self.request("POST", "/api/decide", body, self.token, Host="evil.example:18737")[0], 403)
        self.assertEqual(self.request("GET", "/", Host="evil.example:18737")[0], 421)
        self.assertEqual(self.request("GET", "/api/events")[0], 401)
        self.assertEqual(self.request("GET", "/api/art")[0], 401)
        for path in ("/../config.py", "/desktop.js", "/%2e%2e/web.py"):
            self.assertIn(self.request("GET", path)[0], (401, 404))
        self.assertIn(r["id"], self.hub.store.requests)
        self.hub.decide(r["id"], "deny", "test")

    def test_stream_and_revoke(self):
        token = self.pair()
        c = http.client.HTTPConnection("127.0.0.1", 18737, timeout=5)
        c.request("GET", "/api/events", headers={"Cookie": f"islet={token}"})
        r = c.getresponse()
        seen = b""
        while b"event: agents" not in seen:
            seen += r.readline()
        self.hub.pairing.revoke(self.hub.pairing.check(token)["id"])
        self.assertEqual(self.request("POST", "/api/decide", {"id": "x", "decision": "allow"}, token)[0], 401)
        c.close()

    def test_pairing_codes(self):
        pair = pairing.Pairing(TMP / "devices.json")
        code, _ = pair.new_code()
        token = pair.redeem(code, "a")
        self.assertIsNone(pair.redeem(code, "b"), "single use")
        self.assertNotIn(token, (TMP / "devices.json").read_text())
        self.assertIsNotNone(pairing.Pairing(TMP / "devices.json").check(token))
        code, _ = pair.new_code()
        for _ in range(5):
            self.assertIsNone(pair.redeem("WRONG", "c"))
        self.assertIsNone(pair.redeem(code, "c"), "locked after five tries")
        code, _ = pair.new_code()
        pair.expires = 0
        self.assertIsNone(pair.redeem(code, "d"))


class Tls(unittest.TestCase):
    def test_chain_is_valid_for_this_host_only(self):
        chain, key, ca, _ = certs.ensure("192.168.0.9", "box.local", TMP / "tls")
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        for args, ok in ((["-verify_ip", "192.168.0.9"], True), (["-verify_hostname", "box.local"], True), (["-verify_ip", "192.168.0.8"], False)):
            r = subprocess.run(["openssl", "verify", "-purpose", "sslserver", "-x509_strict", *args, "-CAfile", ca, chain], capture_output=True, text=True)
            self.assertEqual(r.returncode == 0, ok, r.stderr)
        again = certs.ensure("192.168.0.10", "box.local", TMP / "tls")
        self.assertEqual(ca.read_bytes(), again[2].read_bytes(), "a new IP keeps the authority a phone may trust")

    def test_ca_cannot_vouch_for_public_sites(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        _, _, ca, _ = certs.ensure("192.168.0.9", "box.local", TMP / "tls2")
        ca_key = serialization.load_pem_private_key((TMP / "tls2/ca.key").read_bytes(), None)
        key = ec.generate_private_key(ec.SECP256R1())
        evil = certs._build(certs._name("bank.example"), x509.load_pem_x509_certificate(ca.read_bytes()).subject, key, ca_key,
                            [(x509.SubjectAlternativeName([x509.DNSName("bank.example")]), False)])
        (TMP / "evil.crt").write_bytes(evil.public_bytes(serialization.Encoding.PEM))
        r = subprocess.run(["openssl", "verify", "-CAfile", ca, TMP / "evil.crt"], capture_output=True, text=True)
        self.assertIn("permitted subtree violation", r.stderr)

    def test_lan_server_speaks_tls(self):
        lan = next((c for c in network.candidates() if c["mode"] == "lan"), None)
        if not lan:
            self.skipTest("no local network")
        hub = hubmod.Hub()
        server = web.PhoneServer(hub, lan, 18738)
        server.start()
        try:
            ctx = ssl.create_default_context(cafile=str(server.ca))
            stalled = socket.create_connection((lan["ip"], 18738))  # never finishes its handshake
            c = http.client.HTTPSConnection(lan["ip"], 18738, context=ctx, timeout=5)
            c.request("GET", "/api/me")
            self.assertEqual(json.loads(c.getresponse().read()), {"paired": False, "secure": True})
            stalled.close()
            c.close()
        finally:
            server.stop()


class Misc(unittest.TestCase):
    def test_thermal(self):
        self.assertEqual([system.thermal_state(t, 100, False) for t in (50, 80, 92, 98)], ["nominal", "fair", "serious", "critical"])
        self.assertEqual(system.thermal_state(60, 100, True), "serious")

    def test_network_choice(self):
        found = [{"iface": "wlo1", "ip": "192.168.0.2", "subnet": "192.168.0.0/24", "mode": "lan"}]
        self.assertEqual(network.desired({"mode": "off"}, found), (None, None))
        where, reason = network.desired({"mode": "lan", "iface": "wlo1", "network": "another-network"}, found)
        self.assertIsNone(where)
        self.assertIn("different network", reason)
        self.assertFalse(network.TUNNEL.match("wg-mullvad"))
        self.assertFalse(network.is_private("8.8.8.8"))

    def test_config_merge_is_reversible(self):
        original = {"theme": "dark", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "rtk hook claude"}]}]}}
        once = install.with_hooks(original, "claude")
        self.assertEqual(install.with_hooks(once, "claude"), once)
        self.assertEqual(once["hooks"]["PreToolUse"][0], original["hooks"]["PreToolUse"][0])
        self.assertEqual(install.without_hooks(once), original)

    def test_broken_settings_are_not_touched(self):
        f = TMP / "settings.json"
        f.write_text("{ nope")
        with self.assertRaises(SystemExit):
            install.edit_json(f, lambda c: install.with_hooks(c, "claude"))
        self.assertEqual(f.read_text(), "{ nope")


if __name__ == "__main__":
    unittest.main()
