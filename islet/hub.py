"""Wires the pieces together and runs the background loops."""
import json
import os
import socket
import threading
import time

from . import intake, link, network, paths
from .config import Config
from .pairing import Pairing
from .store import Store
from .system import System
from .weather import Weather, find_city
from .web import PhoneServer

if paths.WINDOWS:
    from .media_windows import Media
    from .gemini import Gemini
    from .messages_windows import Messages
    from .discord_rpc import Discord
else:
    from .media import Media
    from .messages_linux import Messages
    Gemini = Discord = None  # talking to Gemini, and Discord's servers and calls, are Windows only


class Hub:
    def __init__(self):
        self.config = Config()
        self.store = Store()
        self.intake = intake.Intake(self.store, self.config)
        self.system, self.media, self.weather = System(), Media(), Weather(self.config)
        self.messages = Messages(self.config) if Messages else None
        self.gemini = Gemini(self.config) if Gemini else None
        self.discord = Discord(self.config) if Discord else None
        if self.discord:
            self.discord.looking = lambda: self.watchers > 0  # who is in each voice channel, only while the island is open
        self.pairing = Pairing()
        self.status = {}            # latest system/media/weather reading
        self.phone = None           # running PhoneServer
        self.phone_info = {"mode": "off"}
        self.status_listeners, self.phone_listeners = [], []
        self.watchers = 0           # open views that show live numbers
        self.kick = threading.Event()
        self.phone_lock = threading.Lock()

    def start(self):
        self.intake.start()
        if self.messages:
            self.messages.start()
        if self.discord:
            self.discord.start()
        for target in (self._sample_loop, self._watch_loop):
            threading.Thread(target=target, daemon=True).start()

    def stop(self):
        self.intake.stop()
        if self.phone:
            self.phone.stop()

    # -- readings -----------------------------------------------------------
    def agents(self):
        return {"now": time.time(), "host": socket.gethostname(), **self.store.snapshot()}

    def watch(self, delta):
        self.watchers += delta
        if delta > 0:
            self.kick.set()
            if self.discord:
                self.discord.rooms_at = 0  # opening the island: look again now

    def _sample_loop(self):
        while True:
            self.status = {"now": time.time(), "system": self.system.read(), "media": self.media.read(), "weather": self.weather.read()}
            for fn in list(self.status_listeners):
                fn()
            self.kick.wait(2 if self.watchers > 0 else 10)
            self.kick.clear()

    def _watch_loop(self):
        ticks = 0
        while True:
            self.store.prune(link.alive)
            self._check_interrupted()
            if ticks % 3 == 0:
                self.sync_phone()
            ticks += 1
            time.sleep(3)

    def _check_interrupted(self):
        """Claude Code has no hook for Esc. Its transcript records it, so look there once a
        working session goes quiet. If that format changes, idle_prompt still catches it."""
        with self.store.lock:
            quiet = [s for s in self.store.sessions.values()
                     if s.agent == "claude" and s.transcript and s.state in ("working", "permission", "waiting")
                     and not s.turn_ended and time.time() - s.updated > 2]
        for s in quiet:
            if interrupted(s.transcript, s.turn_started or 0):
                self.store.drop_requests(s.key)
                self.store.update(s, "idle", activity="Interrupted")

    # -- actions ------------------------------------------------------------
    def decide(self, rid, decision, source, answers=None):
        request = self.store.requests.get(rid)
        ok = self.store.decide(rid, decision, answers)
        if ok:
            self._log(request, decision, source)
        return ok

    def reply(self, key, text):
        """Send the user's message to an idle agent. Returns what went wrong, or None."""
        text = text.strip()
        if not 0 < len(text) <= 20_000:
            return "Write a message of up to 20,000 characters."
        return None if self.store.send_reply(key, text) else "This session is no longer waiting. Open it to see what it is doing."

    def open_session(self, key):
        """Bring the agent's own window forward. Returns what went wrong, or None."""
        s = self.store.sessions.get(key)
        if s and s.proc and paths.WINDOWS:
            from . import windows
            if windows.show_process(s.proc[0]):
                return None
        return "Islet could not find this session's window."

    @staticmethod
    def _log(r, decision, source):
        """Who answered what, without command contents (they can hold secrets)."""
        paths.private_dir(paths.STATE)
        fd = os.open(paths.STATE / "decisions.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "decision": decision, "from": source,
                                "agent": r.agent, "project": r.project, "tool": r.tool}) + "\n")

    def set_city(self, name):
        name = name.strip()
        city = None
        if name:
            try:
                city = find_city(name)
            except (OSError, ValueError, KeyError):
                return "Could not reach Open-Meteo. Check your connection and try again."
            if not city:
                return f"No city called “{name}” found."
        self.config.set("weather", city)
        self.weather.reset()
        self.kick.set()
        return None

    # -- phone access -------------------------------------------------------
    def set_phone(self, mode, iface=None):
        current = self.config.get("phone")
        net = network.network_id(iface) if mode == "lan" else None
        self.config.set("phone", {**current, "mode": mode, "iface": iface, "network": net})
        if mode == "off":
            self.pairing.cancel()
        self.sync_phone()

    def sync_phone(self):
        """Make the running server match the settings and the network we are on."""
        with self.phone_lock:
            settings = self.config.get("phone")
            want, reason = network.desired(settings)
            have = self.phone and (self.phone.iface, self.phone.ip)
            if have and (not want or have != (want["iface"], want["ip"])):
                self.phone.stop()
                self.phone = None
            if want and not self.phone:
                try:
                    server = PhoneServer(self, want, settings["port"])
                    server.start()
                    self.phone = server
                except OSError as e:
                    reason = f"Could not listen on {want['ip']}:{settings['port']} ({e.strerror or e})"
            info = {"mode": settings["mode"], "iface": settings["iface"], "reason": reason}
            if self.phone:
                info.update(self.phone.info(), firewall=network.firewall_command(want, settings["port"]), firewallHint=network.FIREWALL_HINT)
            if info != self.phone_info:
                self.phone_info = info
                for fn in list(self.phone_listeners):
                    fn()


def interrupted(transcript, since):
    try:
        if os.path.getmtime(transcript) < since:
            return False
        with open(transcript, "rb") as f:
            f.seek(max(0, os.path.getsize(transcript) - 16384))
            lines = f.read().splitlines()
    except OSError:
        return False
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") not in ("user", "assistant"):
            continue
        content = (entry.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else [{"text": content}]
        return entry["type"] == "user" and any(
            isinstance(b, dict) and str(b.get("text") or "").startswith("[Request interrupted by user") for b in blocks)
    return False
