"""Run with: python3 -m unittest discover tests"""
import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox  # noqa: E402
from sandbox import WINDOWS  # noqa: E402

TMP = sandbox.create("islet-")

from islet import adapters, certs, demo, describe, hub as hubmod, install, link, network, pairing, store, system, web  # noqa: E402

# Git for Windows brings one, but not on the PATH.
OPENSSL = shutil.which("openssl") or r"C:\Program Files\Git\usr\bin\openssl.exe"


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=WINDOWS)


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

    def test_notes_between_agents_are_not_your_prompt(self):
        self.send("UserPromptSubmit", prompt="build it")
        self.send("Stop", last_assistant_message="Done.")
        self.send("UserPromptSubmit", prompt='\n<agent-message from="x">report</agent-message>')
        self.assertEqual((self.s()["state"], self.s()["prompt"]), ("working", "build it"))

    def test_question_means_waiting(self):
        self.send("UserPromptSubmit", prompt="x")
        self.send("Stop", last_assistant_message="Which one do you want?**")
        self.assertEqual(self.s()["state"], "waiting")
        self.assertIsNotNone(self.s()["turnEnded"])
        self.send("UserPromptSubmit", prompt="the first")
        self.assertIsNone(self.send("PermissionRequest", tool_name="AskUserQuestion", tool_input={"questions": [{"question": "A or B?"}]}), "unknown shape")
        self.assertEqual((self.s()["state"], self.s()["message"]), ("waiting", "A or B?"))

    def test_question_is_answered_with_its_options(self):
        data = {"questions": [{"question": "Which?", "header": "H", "options": [{"label": "A\u202e", "description": "a"}, {"label": "B", "description": "b"}], "multiSelect": False},
                              {"question": "Extras?", "header": "E", "options": [{"label": "X"}, {"label": "Y"}], "multiSelect": True}]}
        self.send("UserPromptSubmit", prompt="x")
        ask = self.send("PermissionRequest", tool_name="AskUserQuestion", tool_input=data)
        self.assertEqual(ask.card["questions"][0]["options"][0]["label"], "A⟨U+202E⟩")
        r = self.store.open_request(ask.session, ask.tool, ask.card, 60)
        self.assertEqual(self.s()["state"], "waiting")
        ok = [{"picked": [0], "text": ""}, {"picked": [1, 0], "text": "Z"}]
        for decision, answers in (("allow", None), ("deny", None), ("answer", None), ("answer", ok[:1]), ("answer", [{"picked": [2], "text": ""}, ok[1]]),
                                  ("answer", [{"picked": [0, 1], "text": ""}, ok[1]]), ("answer", [{"picked": [True], "text": ""}, ok[1]]), ("answer", [{"picked": [], "text": " "}, ok[1]])):
            self.assertFalse(self.store.decide(r.id, decision, answers), (decision, answers))
        self.assertTrue(self.store.decide(r.id, "answer", ok))
        out = json.loads(ask.encode(r.decision, r.answers))["hookSpecificOutput"]["decision"]
        self.assertEqual(out["updatedInput"], {**data, "answers": {"Which?": "A\u202e", "Extras?": "X, Y, Z"}})
        self.assertEqual((out["behavior"], self.s()["state"]), ("allow", "working"))
        plain = self.send("PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})
        p = self.store.open_request(plain.session, plain.tool, plain.card, 60)
        self.assertFalse(self.store.decide(p.id, "answer", []), "only questions take answers")
        self.assertIsNone(self.send("PermissionRequest", "codex", tool_name="AskUserQuestion", tool_input=data))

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
        p = subprocess.Popen([str(sandbox.HOOK), agent], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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

    def listen(self, sid):
        p = subprocess.Popen([str(sandbox.HOOK), "claude", "reply"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close(), p.stderr.close()))
        p.stdin.write(json.dumps({"session_id": sid, "hook_event_name": "Stop", "cwd": "/tmp/p"}).encode())
        p.stdin.close()
        return p

    def session(self, sid):
        return next((s for s in self.hub.store.snapshot()["sessions"] if s["id"] == f"claude:{sid}"), {})

    def test_message_wakes_an_idle_session(self):
        p = self.listen("idle")
        until(lambda: self.session("idle").get("canReply"))
        self.assertIsNotNone(self.hub.reply("claude:idle", "  "))
        self.assertIsNone(self.hub.reply("claude:idle", "go on → ação"))
        self.assertEqual((p.wait(5), p.stdout.read()), (2, b""))
        self.assertTrue(p.stderr.read().decode().endswith("\n\ngo on → ação"))
        s = self.session("idle")
        self.assertEqual((s["state"], s["prompt"], s["canReply"]), ("working", "go on → ação", False))
        self.assertIsNotNone(self.hub.reply("claude:idle", "again"), "one message per turn")

    def test_typing_in_the_agent_releases_the_wait(self):
        p = self.listen("typed")
        until(lambda: self.session("typed").get("canReply"))
        typed = self.hook(session_id="typed", hook_event_name="UserPromptSubmit", prompt="x")
        self.assertEqual(typed.wait(5), 0)
        typed.stdout.close()
        typed.stderr.close()
        self.assertEqual((p.wait(5), p.stdout.read(), p.stderr.read()), (0, b"", b""))
        p = self.listen("typed")
        until(lambda: self.session("typed").get("canReply"))
        p.kill()
        until(lambda: not self.session("typed")["canReply"])

    def test_socket_cannot_write_to_an_agent(self):
        p = self.listen("quiet")
        until(lambda: self.session("quiet").get("canReply"))
        demo.send("claude", {"session_id": "quiet", "hook_event_name": "Notification", "text": "do it", "reply": "do it"})
        self.assertIsNone(p.poll())
        self.assertEqual(self.request("POST", "/api/reply", {"id": "claude:quiet", "text": "x"}, self.token)[0], 404, "the phone cannot either")

    def test_islet_not_running(self):
        r = subprocess.run([str(sandbox.HOOK), "claude"], input=b'{"hook_event_name":"PermissionRequest"}',
                           capture_output=True, env={**os.environ, "ISLET_SOCKET": "/nonexistent"}, timeout=5)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))

    def test_junk_on_the_socket(self):
        for junk in (b"hello\n", b'{"agent":"claude","size":-1}\n', b'{"agent":"claude","size":2}\n[]', b'{"agent":"claude","size":900}\n{}'):
            s = link.connect()
            s.sendall(junk)
            if not WINDOWS:  # pipes cannot be closed one way; there the five-second limit ends it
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
        if not WINDOWS:
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        for args, ok in ((["-verify_ip", "192.168.0.9"], True), (["-verify_hostname", "box.local"], True), (["-verify_ip", "192.168.0.8"], False)):
            r = subprocess.run([OPENSSL, "verify", "-purpose", "sslserver", "-x509_strict", *args, "-CAfile", ca, chain], capture_output=True, text=True)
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
        r = subprocess.run([OPENSSL, "verify", "-CAfile", ca, TMP / "evil.crt"], capture_output=True, text=True)
        self.assertIn("permitted subtree violation", r.stderr)

    @unittest.skipIf(WINDOWS and not os.environ.get("ISLET_TEST_LAN"), "Windows Firewall would ask about Python; set ISLET_TEST_LAN=1 to run it")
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

    def test_settings_keep_their_text(self):
        f = TMP / "accents.json"
        f.write_bytes(b"\xef\xbb\xbf" + '{"note": "ação → ok"}'.encode())
        self.assertTrue(install.edit_json(f, lambda c: install.with_hooks(c, "codex")))
        self.assertEqual(json.loads(f.read_bytes().decode())["note"], "ação → ok")
        self.assertTrue(install.connected(f))

    def test_powershell_is_a_shell(self):
        card = describe.describe("PowerShell", {"command": "Remove-Item x", "description": "Clean"})
        self.assertEqual((card["title"], card["note"], card["partial"]), ("Run a command", "Clean", False))
        self.assertEqual(describe.activity("PowerShell", {"command": "ls"}), "Running ls")


@unittest.skipIf(WINDOWS, "Linux only")
class LinuxApps(unittest.TestCase):
    def test_row_of_apps(self):
        from islet import apps_linux as apps
        stack = [("a1", 1), ("a2", 1), ("b", 2), ("c", 3)]  # most recently used first
        self.assertEqual(apps.choose_previous(stack, 1), "b", "not another window of the same app")
        self.assertEqual(apps.choose_previous(stack, 0), "a1")
        self.assertIsNone(apps.choose_previous(stack[:2], 1))
        self.assertIsNone(apps.icon("not.installed.anywhere.desktop"))
        self.assertEqual([apps.key(a["id"]) for a in apps.chosen(None)], ["claude", "whatsapp", "discord"], "a new installation")
        mine = [{"id": "firefox.desktop", "name": "Firefox"}, {"id": "x.desktop", "name": "X"}, {"id": "x.desktop", "name": "Twice"}, {"id": 3}]
        self.assertEqual(apps.chosen(mine), mine[:2])
        self.assertEqual(apps.chosen([]), [], "an empty row is a choice too")
        self.assertRegex(apps.key("firefox.desktop"), r"^a[0-9a-f]{12}$")

    def test_whatsapp_opens_ferdium(self):
        from islet import apps_linux as apps
        listed = [mock.Mock(get_id=lambda i=i: i, get_display_name=lambda n=n: n, should_show=lambda: True)
                  for i, n in (("zed.desktop", "Zed"), ("agua.desktop", "\u00e1gua"), (apps.FERDIUM, "Ferdium"))]
        with mock.patch.object(apps.Gio.AppInfo, "get_all", return_value=listed):
            self.assertEqual([a["name"] for a in apps.installed()], ["\u00e1gua", "Ferdium", "WhatsApp", "Zed"])
        with mock.patch.object(apps.Gio.AppInfo, "get_all", return_value=listed[:2]):
            self.assertNotIn("WhatsApp", [a["name"] for a in apps.installed()], "only with Ferdium")
        with mock.patch.object(apps.Gio.DesktopAppInfo, "new", return_value=None) as new:
            self.assertIsNone(apps.icon(apps.WHATSAPP))
            new.assert_called_with(apps.FERDIUM)


@unittest.skipIf(WINDOWS, "Linux only")
class LinuxMessages(unittest.TestCase):
    def setUp(self):
        from islet import messages_linux
        self.m = messages_linux
        self.config = mock.Mock(get=lambda key: {"on": True})

    def test_only_ferdium_and_discord_are_kept(self):
        self.assertEqual(self.m.which("Ferdium", {}), "whatsapp")
        self.assertEqual(self.m.which("", {"desktop-entry": "org.ferdium.Ferdium"}), "whatsapp")
        self.assertEqual(self.m.which("discord", {}), "discord")
        self.assertIsNone(self.m.which("Thunderbird", {"desktop-entry": "thunderbird"}))
        self.assertEqual(self.m.clean("<b>Oi</b> &amp; tchau\n\u202esegredo", 80), "Oi & tchau segredo")
        box = self.m.Messages(self.config)
        box.state["on"] = True
        self.assertFalse(box.add(None, "Bank", "Your code is 1234"), "other apps' texts are never kept")
        self.assertTrue(box.add("whatsapp", "Ana", "Oi!", at=100))
        self.assertFalse(box.add("whatsapp", "Ana", "Oi!", at=102), "the same message posted again")
        self.assertTrue(box.add("whatsapp", "Ana", "Oi!", at=200))
        for i in range(30):
            box.add("discord", f"#{i}", "hello", at=300 + i)
        items = box.state["items"]
        self.assertEqual(len(items), self.m.KEEP)
        self.assertEqual(items[0]["who"], "#29", "newest first")
        self.assertFalse(items[0]["canReply"])
        self.assertIsNotNone(box.reply(items[0]["id"], "hi"))
        with mock.patch.object(self.m.GLib, "idle_add") as later:
            box.open(items[0]["id"])
        later.assert_called_once()
        self.assertNotIn(items[0]["id"], [m["id"] for m in box.state["items"]], "opened ones go away")

    def test_reads_notify_calls_on_the_bus(self):
        from gi.repository import Gio, GLib
        try:
            Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            self.skipTest("no session bus")
        box = self.m.Messages(self.config)
        box.start()
        self.assertTrue(box.state["ready"], box.state)
        # Sent to a connection of our own rather than the real notification service, so nothing pops up.
        target = Gio.DBusConnection.new_for_address_sync(Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
                                                         Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        sender = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        for app in ("Ferdium", "Other"):
            try:
                sender.call_sync(target.get_unique_name(), "/org/freedesktop/Notifications", "org.freedesktop.Notifications", "Notify",
                                 GLib.Variant("(susssasa{sv}i)", (app, 0, "", "Ana", "Chego <i>às 8</i>", [], {}, -1)), None, 0, 2000, None)
            except GLib.Error:
                pass  # nobody answers there, which is the point
        for _ in range(50):
            if box.state["items"]:
                break
            time.sleep(0.05)
        self.assertEqual([(m["app"], m["who"], m["text"]) for m in box.state["items"]], [("whatsapp", "Ana", "Chego às 8")])
        self.config.get = lambda key: {"on": False}
        box.turn(False)
        self.assertEqual(box.state["items"], [], "turning off forgets them")
        target.close_sync(None)


@unittest.skipUnless(WINDOWS, "Windows only")
class Windows(unittest.TestCase):
    def test_pipe_has_a_secret_name_and_one_owner(self):
        from islet import link_windows
        with mock.patch.dict(os.environ):
            del os.environ["ISLET_SOCKET"]
            names = set()
            for _ in range(2):
                listener = link.Listener()
                name = link_windows.NAME_FILE.read_text()
                names.add(name)
                self.assertRegex(name, r"^\\\\\.\\pipe\\islet-[0-9a-f]{32}$")
                # Nobody but this user, not even for reading.
                sddl = subprocess.run(["powershell", "-NoProfile", "-Command",
                                       f"$p = New-Object IO.Pipes.NamedPipeClientStream('.', '{name[9:]}', 'InOut'); $p.Connect(2000); "
                                       "$p.GetAccessControl().Access | ForEach-Object { $_.IdentityReference.Value }; [Security.Principal.WindowsIdentity]::GetCurrent().Name"],
                                      capture_output=True, text=True).stdout.split("\n")
                who = [line.strip() for line in sddl if line.strip()]
                self.assertEqual(len(who), 2, who)
                self.assertEqual(who[0], who[1])
                with self.assertRaises(SystemExit):
                    link.Listener()
                listener.close()
                self.assertFalse(link_windows.NAME_FILE.exists())
            self.assertEqual(len(names), 2)

    def test_agent_is_found_behind_a_shell(self):
        me = link.agent_process(os.getpid(), True)
        self.assertEqual(me[0], os.getpid())
        self.assertTrue(link.alive(me))
        self.assertFalse(link.alive((me[0], me[1] - 5)))
        p = subprocess.Popen(["cmd", "/c", "ping -n 4 127.0.0.1 >nul"])
        self.assertEqual(link.agent_process(p.pid, True)[0], os.getpid())
        p.kill()
        p.wait()

    def test_path_is_changed_and_restored(self):
        from islet.windows import changed_path
        for before in ("", r"C:\a;%USERPROFILE%\b", r"C:\a;;C:\b", "C:\\a;", "C:\\a;;"):
            after = changed_path(before, r"C:\Islet", True)
            self.assertEqual(changed_path(after, "C:\\islet\\", True), after)
            self.assertEqual(changed_path(after, r"C:\Islet", False), before)

    def test_messages_keep_only_the_two_apps(self):
        from islet import messages_windows as mw
        m = mw.Messages(mock.Mock())
        self.assertFalse(hubmod.Hub().config.get("messages")["on"], "off until the user turns it on")
        rows = [(1, "com.squirrel.Discord.Discord", ["Bia (#geral)", "oi\n\u202etudo\u0007 bem? \U0001f469\u200d\U0001f4bb"], 100.0),
                (2, "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", ["Ana", "x" * 5000], 200.0),
                (3, "Microsoft.Outlook", ["Bank", "secret"], 300.0), (4, "com.squirrel.Discord.Discord", ["", " "], 400.0)]
        with mock.patch.object(m, "_fetch", lambda: rows):
            state = m._read()
        self.assertEqual([(i["app"], i["who"]) for i in state["items"]], [("whatsapp", "Ana"), ("discord", "Bia (#geral)")])
        self.assertEqual(state["items"][1]["text"], "oi tudo bem? \U0001f469\u200d\U0001f4bb")
        self.assertEqual(len(state["items"][0]["text"]), 2001)
        with mock.patch.object(m, "_fetch", lambda: None):
            self.assertEqual((m._read()["allowed"], m._read()["items"]), (False, []))

    def test_messages_stay_until_closed(self):
        from islet import messages_windows as mw
        m = mw.Messages(mock.Mock())
        app = "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"
        row = lambda n, text="oi": (n, app, ["Ana", text], 1000.0 + 10 * n)  # noqa: E731
        ids = lambda: [i["id"].split("-")[0] for i in m._read()["items"]]  # noqa: E731
        rows = [row(1), row(2, "dois")]
        with mock.patch.object(m, "_fetch", lambda: list(rows)), mock.patch.object(mw, "UserNotificationListener"), \
                mock.patch.object(m, "_target", lambda key, app_id: mw.toast.Target(app_id)):
            self.assertEqual(ids(), ["2", "1"])
            rows.clear()
            self.assertEqual(ids(), ["2", "1"], "WhatsApp took its notifications back")
            rows.append((9, app, ["Ana", "dois"], 1021.0))
            self.assertEqual(ids(), ["2", "1"], "the same message under another number")
            m.dismiss(m._read()["items"][0]["id"])
            rows[:] = [row(2, "dois")]
            self.assertEqual(ids(), ["1"], "closed, while Windows still lists it")
            rows[:] = [row(n, f"n{n}") for n in range(10, 40)]
            self.assertEqual(len(ids()), mw.KEEP)
            m.dismiss(m._read()["items"][0]["id"])
            self.assertEqual(len(ids()), mw.KEEP - 1, "old ones do not come back as new")

    def test_reply_goes_through_the_notification(self):
        from islet import messages_windows as mw, toast_windows as toast
        app = "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"
        xml = ("<toast launch='action=open&amp;chat=1'><visual/><actions><input id='box' type='text'/><action content='Mute' arguments='mute' activationType='background'/>"
               "<action content='Reply' arguments='action=reply&amp;chat=1' activationType='background' hint-inputId='box'/></actions></toast>")
        target = toast.parse(app, xml)
        self.assertEqual((target.launch, target.reply, target.box), ("action=open&chat=1", "action=reply&chat=1", "box"))
        discord = toast.parse("com.squirrel.Discord.Discord", "<toast><visual/></toast>")
        self.assertEqual((discord.launch, discord.reply), (None, None))
        self.assertIsNone(toast.parse(app, b"<broken").reply)
        m = mw.Messages(mock.Mock())
        m._target = lambda key, app_id: {1: target, 2: discord}[key]
        m._fetch = lambda: [(1, app, ["Ana", "oi"], 100.0), (2, discord.app_id, ["Bia", "oi"], 90.0)]
        items = m._read()["items"]
        self.assertEqual([i["canReply"] for i in items], [True, False])
        with mock.patch.object(toast, "_activate") as call, mock.patch.object(toast.os, "startfile") as start, mock.patch.object(mw, "UserNotificationListener") as listener:
            remove = listener.current.remove_notification
            m.dismiss("unknown")
            remove.assert_not_called()
            m.dismiss(items[1]["id"])
            remove.assert_called_once_with(2)
            self.assertIsNotNone(m.reply(items[1]["id"], "x"))
            self.assertIsNotNone(m.reply("unknown", "x"))
            self.assertIsNotNone(m.reply(items[0]["id"], "  "))
            call.assert_not_called()
            m._fetch = lambda: []  # read elsewhere while the user was typing
            m._read()
            self.assertIsNone(m.reply(items[0]["id"], "já vou\n"))
            call.assert_called_once_with(app, "action=reply&chat=1", {"box": "já vou"})
            self.assertIsNotNone(m.reply(items[0]["id"], "twice"))
            self.assertEqual(m._read()["items"], [], "answered")
            m.open(items[0]["id"])
            call.assert_called_with(app, "action=open&chat=1", {})
            m.open(items[1]["id"])
            m.open("..\\evil")
            start.assert_called_once_with(r"shell:AppsFolder\com.squirrel.Discord.Discord")
            remove.assert_called_with(2)

    def test_back_goes_to_another_app(self):
        from islet import apps_windows as apps
        stack = [(10, 1), (11, 1), (20, 2), (30, 3)]  # most recently used first
        self.assertEqual(apps.choose_previous(stack, 1), 20, "not another window of the same app")
        self.assertEqual(apps.choose_previous(stack, 0), 10)
        self.assertIsNone(apps.choose_previous(stack[:2], 1))
        self.assertIsNone(apps.icon("Not.Installed_0000000000000!App"))
        self.assertEqual([apps.key(a["id"]) for a in apps.chosen(None)], ["claude", "whatsapp", "discord"], "a new installation")
        mine = [{"id": "com.google.gemini.windows", "name": "Gemini"}, {"id": "Some.App!App", "name": "Some"}, {"id": "Some.App!App", "name": "Twice"}, {"id": 3}]
        self.assertEqual(apps.chosen(mine), mine[:2])
        self.assertEqual(apps.chosen([]), [], "an empty row is a choice too")
        self.assertRegex(apps.key("Some.App!App"), r"^a[0-9a-f]{12}$")
        listed = b'[{"Name":"Zed","AppID":"Z!App"},{"Name":"\xc3\xa1gua","AppID":"A!App"},{"Name":"No id"}]'
        with mock.patch.object(apps.subprocess, "run", return_value=mock.Mock(stdout=listed)):
            self.assertEqual(apps.installed(), [{"id": "A!App", "name": "água"}, {"id": "Z!App", "name": "Zed"}])
        with mock.patch.object(apps.subprocess, "run", side_effect=OSError):
            self.assertEqual(apps.installed(), [])
        self.assertTrue(apps.png(1, 1, b"\1\2\3\4").startswith(b"\x89PNG"))

    def test_uninstall_waits_for_files_in_use(self):
        from islet import paths
        base = TMP / "in-use"
        base.mkdir()
        held = open(base / "lock", "w")
        threading.Timer(1.2, held.close).start()
        with mock.patch.object(paths, "BASE", base):
            install.remove_data()
        self.assertFalse(base.exists())

    def test_gemini_conversation(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from islet import gemini as gm
        seen, replies = [], []

        class Google(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                seen.append((self.path, self.headers.get("x-goog-api-key"), json.loads(self.rfile.read(size) or b"null")))
                status, body, *more = replies.pop(0)
                self.send_response(status)
                for k, v in (more[0] if more else {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())
            do_GET = do_POST = answer

        server = HTTPServer(("127.0.0.1", 0), Google)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        key = "AQ." + "k" * 40
        said = lambda text: [{"type": "thought", "signature": "s1"}, {"type": "model_output", "content": [{"type": "text", "text": text}]}]  # noqa: E731
        with mock.patch.object(gm, "API", f"http://127.0.0.1:{server.server_port}/v1beta"):
            g = gm.Gemini(hubmod.Config())
            self.assertIsNotNone(g.save_key("short"))
            replies.append((401, {"error": {"code": "authentication", "message": "no"}}))
            self.assertIn("did not accept", g.save_key(key))
            self.assertFalse(g.state()["key"])
            replies.append((200, {"models": []}))
            self.assertIsNone(g.save_key(f" {key}\n"))
            self.assertTrue(g.state()["key"])
            self.assertNotIn(key.encode(), g.path.read_bytes(), "the key is not stored readable")
            seen.clear()

            replies.append((200, {"status": "completed", "steps": said("Olá!")}))
            g.ask(" oi ")
            self.assertEqual(g.state()["turns"], [{"from": "you", "text": "oi"}, {"from": "gemini", "text": "Olá!"}])
            path, sent_key, body = seen[-1]
            self.assertEqual((path, sent_key, body["store"], body["model"]), ("/v1beta/interactions", key, False, "gemini-3.8-flash"))
            self.assertEqual(body["input"], [{"type": "user_input", "content": [{"type": "text", "text": "oi"}]}])

            replies.append((200, {"status": "incomplete", "steps": said("Dois")}))
            g.ask("e agora?")
            self.assertEqual(seen[-1][2]["input"][1:3], said("Olá!"), "the model's steps go back unchanged")
            self.assertEqual(g.state()["turns"][-1]["text"], "Dois […]")

            for reply, part in (((429, {"error": {"code": "quota_exceeded"}}), "limit"), ((400, {"error": {"code": "safety"}}), "declined"),
                                ((200, {"steps": []}), "no answer"), ((500, {}), "500")):
                replies.append(reply)
                g.ask("de novo")
                state = g.state()
                self.assertIn(part, state["error"])
                self.assertEqual((len(state["turns"]), state["busy"]), (4, False), "a failed message is not kept")
                self.assertNotIn(key, json.dumps(state))

            replies.append((302, {}, {"Location": f"http://127.0.0.1:{server.server_port}/elsewhere"}))
            before = len(seen)
            g.ask("redirect")
            self.assertEqual(len(seen), before + 1, "the key does not follow a redirect")

            g.forget_key()
            self.assertEqual(g.state(), {"key": False, "busy": False, "error": None, "turns": []})
            self.assertFalse(g.path.exists())

    def test_finding_what_plays(self):
        from islet import playing_windows as pw
        self.assertEqual([pw._program(a) for a in ("Brave", "MSEdge", "Chrome", "308046B0AF4A39CB", "Spotify.exe")],
                         ["brave.exe", "msedge.exe", "chrome.exe", "firefox.exe", "spotify.exe"])
        self.assertEqual(pw._same("  Vídeo   ＡＢ\n"), "vídeo ab")
        shown = []
        with mock.patch.object(pw, "_windows", lambda program: [1, 2]), mock.patch.object(pw.windows, "show_window", shown.append), \
                mock.patch.object(pw, "_title", lambda h: {1: "Mail - Brave", 2: "Um Vídeo - YouTube - Brave"}[h]):
            self.assertIsNone(pw.show("Brave", "Um vídeo"))
            self.assertEqual(shown, [2], "the window already on that tab")
            with mock.patch.object(pw, "_select_tab", lambda h, t: h == 1):
                self.assertIsNone(pw.show("Brave", "Outro"))
            self.assertEqual(shown, [2, 1], "a tab that was behind")
        self.assertIsNotNone(pw.show(None, "x"))

    def test_hook_commands(self):
        claude = install.with_hooks({}, "claude")["hooks"]["PreToolUse"][0]["hooks"][0]
        self.assertEqual((claude["command"], claude["args"]), (str(install.HOOK), ["claude"]))
        stop = install.with_hooks({}, "claude")["hooks"]["Stop"]
        self.assertEqual((stop[1]["hooks"][0]["args"], stop[1]["hooks"][0]["asyncRewake"]), (["claude", "reply"], True))
        codex = install.with_hooks({}, "codex")["hooks"]["PreToolUse"][0]["hooks"][0]
        self.assertEqual(codex["command"], codex["commandWindows"])
        for shell in (["cmd", "/d", "/c"], ["powershell", "-NoProfile", "-Command"]):
            r = subprocess.run([*shell, codex["commandWindows"]], input=b"{}", capture_output=True)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""), shell)


if __name__ == "__main__":
    unittest.main()
