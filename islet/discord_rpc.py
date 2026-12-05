"""Discord on the island: your servers and channels, and the call you are in, through the Discord app's own RPC.

The Discord app on this computer listens on a local pipe (discord-ipc-N) for programs the user allows.
Islet talks to it as an application the user created at discord.com/developers, with that
application's ID and secret, which the user pastes on the island. Without Discord's approval, only the
application's owner and testers may use it, which suits one person's own island.

Nothing reads the user's account directly, and no user token is ever touched. The only request to the
internet is the OAuth2 token exchange with discord.com. The secret and the refresh token are kept
encrypted (secret.py); the access token lives in memory. Names of servers, channels and people stay
in memory and never go to the phone.
"""
import json
import os
import queue
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import paths, secret

TOKEN_URL = "https://discord.com/api/oauth2/token"
PORTAL = "https://discord.com/developers/applications"
REDIRECT = "http://127.0.0.1"  # registered in the application; the RPC flow never visits it
SCOPES = ["rpc", "identify", "rpc.voice.read", "rpc.voice.write"]
TEXT, VOICE = {0, 5, 15}, {2, 13}  # text, announcements, forums; voice and stage channels
CALL_EVENTS = ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP")
RETRY = 5          # seconds between looks for the Discord app
ROOMS_EVERY = 4    # seconds between looks at who is in the open server's voice channels
MAX_ROOMS = 40     # voice channels looked at in one server
AUTHORIZE_WAIT = 180


class Problem(Exception):
    """Something to tell the user. `stop` means trying again by itself would not help."""

    def __init__(self, text, stop=False):
        super().__init__(text)
        self.stop = stop


class Regrant(Problem):
    """The saved permission is no longer valid: Discord must ask the user again."""


class Closed(Exception):
    """The Discord app is not running, or went away."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # the secret must not follow to another address


_open = urllib.request.build_opener(_NoRedirect).open


def exchange(client_id, client_secret, form):
    """POST to Discord's token endpoint. Returns its JSON."""
    body = urllib.parse.urlencode({"client_id": client_id, "client_secret": client_secret, **form}).encode()
    request = urllib.request.Request(TOKEN_URL, data=body, headers={"Content-Type": "application/x-www-form-urlencoded",
                                                                    "User-Agent": "Islet (https://github.com/RafaelRM1/islet)"})
    try:
        with _open(request, timeout=20) as r:
            data = json.loads(r.read(1_000_000))
    except urllib.error.HTTPError as e:
        try:
            error = (json.loads(e.read(100_000)) or {}).get("error")
        except (ValueError, AttributeError, OSError):
            error = None
        if error == "invalid_client" or e.code == 401:
            raise Problem("Discord did not accept the application's secret. Copy it again from the Developer Portal.", stop=True) from None
        if error == "invalid_grant":
            raise Regrant("Discord asked to allow Islet again.") from None
        if error == "invalid_request" and form.get("redirect_uri"):
            raise Problem(f"Add {REDIRECT} under Redirects in the application's OAuth2 page, save, and try again.", stop=True) from None
        raise Problem(f"Discord is not answering right now (error {e.code}). Try again.") from None
    except (OSError, ValueError):
        raise Problem("Could not reach Discord. Check your connection.") from None
    if not isinstance(data, dict) or not isinstance(data.get("access_token"), str):
        raise Problem("Discord sent an answer Islet does not understand.")
    return data


class Pipe:
    """The Discord app's local pipe. One thread uses it: Windows serializes I/O on a handle, so a
    read waiting in one thread would hold up a write from another."""

    def __init__(self):
        import ctypes
        import msvcrt
        from ctypes import wintypes as w
        for n in range(10):
            try:
                self.f = open(rf"\\.\pipe\discord-ipc-{n}", "r+b", buffering=0)
                break
            except OSError:
                continue
        else:
            raise Closed()
        self._peek = ctypes.windll.kernel32.PeekNamedPipe
        self._peek.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, w.LPVOID, ctypes.POINTER(w.DWORD), w.LPVOID]
        self._handle, self._w, self._ctypes = msvcrt.get_osfhandle(self.f.fileno()), w, ctypes

    def send(self, op, data):
        body = json.dumps(data).encode()
        try:
            self.f.write(struct.pack("<II", op, len(body)) + body)
        except OSError:
            raise Closed() from None

    def waiting(self):
        """Whether a whole frame header has arrived."""
        have = self._w.DWORD()
        if not self._peek(self._handle, None, 0, None, self._ctypes.byref(have), None):
            raise Closed()
        return have.value >= 8

    def _exact(self, size):
        out = b""
        while len(out) < size:
            try:
                part = self.f.read(size - len(out))
            except OSError:
                raise Closed() from None
            if not part:
                raise Closed()
            out += part
        return out

    def read(self):
        op, size = struct.unpack("<II", self._exact(8))
        if size > 8_000_000:
            raise Closed()
        return op, json.loads(self._exact(size))

    def close(self):
        try:
            self.f.close()
        except OSError:
            pass


def person(vs):
    """What the island shows of someone in a call."""
    user = vs.get("user") or {}
    state = vs.get("voice_state") or {}
    name = vs.get("nick") or user.get("global_name") or user.get("username") or "Someone"
    return {"id": str(user.get("id", "")), "name": str(name)[:60],
            "muted": bool(state.get("self_mute") or state.get("mute") or vs.get("mute")),
            "deafened": bool(state.get("self_deaf") or state.get("deaf"))}


class Discord:
    def __init__(self, config, transport=None):
        self.config = config
        self.transport = transport or Pipe
        self.path = paths.CONFIG / "discord.key"
        self.lock = threading.Lock()
        self.listeners = []
        self.jobs = queue.Queue()
        self.wake = threading.Event()
        self.pipe = None
        self.blocked = None     # a problem only the user can solve; nothing is tried until they act
        self.reload_call = False
        self.started = False
        self.generation = self.connected = 0  # settings changed since the connection was made: start it again
        self.looking = lambda: True  # whether someone can see the island; the hub says
        self._clear()

    def _clear(self):
        self.status, self.error = "off", None
        self.guilds, self.guild, self.channels = [], None, []
        self.call, self.speaking = None, set()
        self.rooms, self.rooms_at = {}, 0  # voice channel id -> people in it, for the open server
        self.mute = self.deaf = False

    # -- what the page sees -------------------------------------------------
    def state(self):
        with self.lock:
            on, ready = self.config.get("discord")["on"], self.status == "ready"
            call = None
            if self.call and ready:
                call = {**{k: self.call[k] for k in ("id", "name", "guild")},
                        "people": [{**p, "speaking": p["id"] in self.speaking} for p in self.call["people"].values()]}
            channels = []
            for c in self.channels if ready else []:
                if c["kind"] == "voice":
                    # The call you are in is followed live; the others are looked at every few seconds.
                    c = {**c, "people": call["people"] if call and call["id"] == c["id"] else self.rooms.get(c["id"], [])}
                channels.append(c)
            return {"on": on, "setup": self._has_setup(), "status": self.status if on else "off", "error": self.blocked or self.error,
                    "guilds": self.guilds if ready else [], "guild": self.guild, "channels": channels,
                    "call": call, "mute": self.mute, "deaf": self.deaf}

    def _changed(self):
        for fn in list(self.listeners):
            fn()

    def _set(self, **values):
        with self.lock:
            for k, v in values.items():
                setattr(self, k, v)
        self._changed()

    # -- settings -----------------------------------------------------------
    def _has_setup(self):
        return bool(self.config.get("discord").get("client_id")) and self.path.exists()

    def _secrets(self):
        try:
            data = json.loads(secret.reveal(self.path.read_bytes()))
        except (OSError, ValueError):
            raise Problem("Islet could not read the saved secret. Paste it again.", stop=True) from None
        return data if isinstance(data, dict) else {}

    def _keep(self, data):
        paths.private_dir(self.path.parent)
        paths.write_private(self.path, secret.protect(json.dumps(data).encode()))

    def setup(self, client_id, client_secret):
        """Keep the application's ID and secret, then connect. Returns what went wrong, or None."""
        client_id, client_secret = str(client_id).strip(), str(client_secret).strip()
        if not (client_id.isdigit() and 15 <= len(client_id) <= 22):
            return "The Application ID is the long number on the application's General Information page."
        if not (20 <= len(client_secret) <= 100 and client_secret.isascii() and client_secret.isprintable() and " " not in client_secret):
            return "That does not look like a Client Secret. Copy it from the application's OAuth2 page."
        self._keep({"secret": client_secret})
        self.config.set("discord", {**self.config.get("discord"), "on": True, "client_id": client_id})
        self.generation += 1  # after the new settings are in place, which the next connection reads
        self._retry()
        return None

    def forget(self):
        """Remove the application's secret and the permission it was given."""
        self.path.unlink(missing_ok=True)
        self.config.set("discord", {**self.config.get("discord"), "on": False, "client_id": None})
        self.generation += 1
        self._retry()

    def turn(self, on):
        self.config.set("discord", {**self.config.get("discord"), "on": bool(on)})
        self._retry()

    def _retry(self):
        self.blocked = None
        self.wake.set()
        self._changed()

    def retry(self):
        self._retry()

    # -- what the user does on the island ---------------------------------------
    def pick_guild(self, guild_id):
        self.jobs.put(("guild", str(guild_id)))
        self.wake.set()

    def join(self, channel_id):
        self.jobs.put(("join", str(channel_id)))
        self.wake.set()

    def leave(self):
        self.jobs.put(("leave", None))
        self.wake.set()

    def toggle(self, what):
        if what in ("mute", "deaf"):
            self.jobs.put((what, None))
            self.wake.set()

    def link(self, channel_id):
        """discord:// address of a text channel of the open server, or None."""
        with self.lock:
            ok = self.guild and any(c["id"] == channel_id and c["kind"] == "text" for c in self.channels)
            return f"discord://-/channels/{self.guild}/{channel_id}" if ok else None

    # -- the connection, all on one thread ----------------------------------------
    def start(self):
        if not self.started:
            self.started = True
            threading.Thread(target=self._run, daemon=True).start()

    def _wanted(self):
        return self.config.get("discord")["on"] and self._has_setup() and not self.blocked

    def _run(self):
        while True:
            if not self._wanted():
                self._drop()
                self._set(status="setup" if self.config.get("discord")["on"] and not self._has_setup() else "off")
                self.wake.wait()
                self.wake.clear()
                continue
            try:
                if self.pipe and self.connected != self.generation:
                    self._drop()
                if not self.pipe:
                    self._connect()
                self._pump()
            except Closed:
                self._drop()
                self._set(status="closed", error=None)
                self.wake.wait(RETRY)
                self.wake.clear()
            except Problem as e:
                self._drop()
                if e.stop:
                    self.blocked = str(e)
                self._set(status="error", error=str(e))
                self.wake.wait(RETRY * 4)
                self.wake.clear()

    def _drop(self):
        while True:  # what was asked of the old connection no longer applies
            try:
                self.jobs.get_nowait()
            except queue.Empty:
                break
        if self.pipe:
            self.pipe.close()
            self.pipe = None
        with self.lock:
            self._clear()

    def _pump(self):
        while self.pipe and self._wanted() and self.connected == self.generation:
            while self.pipe.waiting():
                self._event(self.pipe.read()[1])
            if self.reload_call:
                self._load_call()
                self.rooms_at = 0  # someone moved: look at the other channels now too
            if self.guild and self.looking() and time.monotonic() - self.rooms_at > ROOMS_EVERY:
                self._look_at_rooms()
            try:
                kind, value = self.jobs.get(timeout=0.08)
            except queue.Empty:
                continue
            try:
                self._do(kind, value)
            except Problem as e:
                self._set(error=str(e))

    def _read(self, timeout):
        end = time.monotonic() + timeout
        while not self.pipe.waiting():
            if time.monotonic() > end:
                raise Problem("Discord stopped answering. Islet will try again.")
            time.sleep(0.02)
        op, data = self.pipe.read()
        if op == 2:  # Discord closed the connection, with its reason
            raise Problem(f"Discord closed the connection: {data.get('message', 'no reason given')}")
        return data

    def _call(self, cmd, args=None, evt=None, timeout=15):
        nonce = str(uuid.uuid4())
        message = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            message["evt"] = evt
        self.pipe.send(1, message)
        while True:
            data = self._read(timeout)
            if data.get("nonce") != nonce:
                self._event(data)
                continue
            if data.get("evt") == "ERROR":
                problem = data.get("data") or {}
                if cmd == "AUTHORIZE":
                    raise Problem("Islet was not allowed in Discord. Try again to see Discord's question once more.", stop=True)
                raise Problem(f"Discord said no: {problem.get('message', 'unknown error')}")
            return data.get("data") or {}

    def _connect(self):
        self.connected = self.generation
        cid = self.config.get("discord")["client_id"]
        self._set(status="connecting", error=None)
        self.pipe = self.transport()
        self.pipe.send(0, {"v": 1, "client_id": cid})
        try:
            ready = self._read(10).get("evt") == "READY"
        except Problem:
            ready = False
        if not ready:
            raise Problem("Discord did not accept this Application ID. Copy it again from the Developer Portal.", stop=True)
        kept = self._secrets()
        token = None
        if kept.get("refresh"):
            try:
                token = exchange(cid, kept["secret"], {"grant_type": "refresh_token", "refresh_token": kept["refresh"]})
            except Regrant:
                pass
        if not token:
            self._set(status="authorizing")
            code = self._call("AUTHORIZE", {"client_id": cid, "scopes": SCOPES}, timeout=AUTHORIZE_WAIT).get("code")
            if not code:
                raise Problem("Discord did not hand over a permission code. Try again.")
            token = exchange(cid, kept["secret"], {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT})
        if token.get("refresh_token"):
            self._keep({"secret": kept["secret"], "refresh": token["refresh_token"]})
        self._call("AUTHENTICATE", {"access_token": token["access_token"]})
        guilds = [{"id": str(g["id"]), "name": str(g.get("name", ""))[:100]} for g in self._call("GET_GUILDS").get("guilds", [])[:200]]
        settings = self._call("GET_VOICE_SETTINGS")
        for evt in ("VOICE_CHANNEL_SELECT", "VOICE_SETTINGS_UPDATE"):
            self._call("SUBSCRIBE", evt=evt)
        self._set(status="ready", error=None, guilds=guilds, mute=bool(settings.get("mute")), deaf=bool(settings.get("deaf")))
        self._load_call()

    def _load_call(self):
        """Follow the voice channel the user is in, if any."""
        self.reload_call = False
        before = self.call
        channel = self._call("GET_SELECTED_VOICE_CHANNEL") or None
        if before and (not channel or str(channel.get("id")) != before["id"]):
            for evt in CALL_EVENTS:
                try:
                    self._call("UNSUBSCRIBE", {"channel_id": before["id"]}, evt=evt)
                except Problem:
                    pass
        call = None
        if channel and channel.get("id"):
            cid = str(channel["id"])
            if not before or before["id"] != cid:
                for evt in CALL_EVENTS:
                    self._call("SUBSCRIBE", {"channel_id": cid}, evt=evt)
            guild = next((g["name"] for g in self.guilds if g["id"] == str(channel.get("guild_id"))), "")
            people = {}
            for vs in channel.get("voice_states") or []:
                p = person(vs)
                people[p["id"]] = p
            call = {"id": cid, "name": str(channel.get("name") or "Call")[:100], "guild": guild, "people": people}
        self._set(call=call, speaking=set())

    def _event(self, data):
        evt, d = data.get("evt"), data.get("data") or {}
        if evt == "VOICE_CHANNEL_SELECT":
            self.reload_call = True
        elif evt == "VOICE_SETTINGS_UPDATE":
            self._set(mute=bool(d.get("mute", self.mute)), deaf=bool(d.get("deaf", self.deaf)))
        elif evt in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE") and self.call:
            p = person(d)
            with self.lock:
                self.call["people"][p["id"]] = p
            self._changed()
        elif evt == "VOICE_STATE_DELETE" and self.call:
            with self.lock:
                self.call["people"].pop(person(d)["id"], None)
            self._changed()
        elif evt in ("SPEAKING_START", "SPEAKING_STOP"):
            who = str(d.get("user_id", ""))
            with self.lock:
                (self.speaking.add if evt == "SPEAKING_START" else self.speaking.discard)(who)
            self._changed()

    def _look_at_rooms(self):
        """Who is in each voice channel of the open server. Discord tells this only when asked, channel by channel."""
        self.rooms_at = time.monotonic()
        guild, rooms = self.guild, {}
        for c in [c for c in self.channels if c["kind"] == "voice"][:MAX_ROOMS]:
            try:
                found = self._call("GET_CHANNEL", {"channel_id": c["id"]})
            except Problem:
                continue  # a channel Discord will not describe stays without names
            rooms[c["id"]] = [person(vs) for vs in (found.get("voice_states") or [])[:99]]
        if guild == self.guild and rooms != self.rooms:
            self._set(rooms=rooms)

    def _do(self, kind, value):
        if kind == "guild":
            if self.guild == value:
                return self._set(guild=None, channels=[], rooms={})
            if not any(g["id"] == value for g in self.guilds):
                return
            found = self._call("GET_CHANNELS", {"guild_id": value}).get("channels", [])
            channels = [{"id": str(c["id"]), "name": str(c.get("name", ""))[:100], "kind": "voice" if c.get("type") in VOICE else "text"}
                        for c in found if c.get("type") in TEXT | VOICE]
            channels.sort(key=lambda c: c["kind"] == "voice")  # text first, then voice, each in Discord's order
            self._set(guild=value, channels=channels, rooms={}, error=None)
            self._look_at_rooms()
        elif kind == "join":
            if any(c["id"] == value and c["kind"] == "voice" for c in self.channels):
                self._call("SELECT_VOICE_CHANNEL", {"channel_id": value, "force": True}, timeout=30)
                self._set(error=None)
        elif kind == "leave":
            self._call("SELECT_VOICE_CHANNEL", {"channel_id": None}, timeout=30)
        elif kind in ("mute", "deaf"):
            # Decided before asking: Discord's VOICE_SETTINGS_UPDATE may arrive before the answer and change
            # self.mute, and turning it over again after would undo the click.
            want = not getattr(self, kind)
            got = self._call("SET_VOICE_SETTINGS", {kind: want})
            # The answer has Discord's settings as they are now: turning the sound off also mutes the microphone.
            self._set(mute=bool(got.get("mute", self.mute if kind == "deaf" else want)),
                      deaf=bool(got.get("deaf", self.deaf if kind == "mute" else want)))


def open_link(address):
    if address and address.startswith("discord://-/channels/"):
        os.startfile(address)
