"""A stand-in for the Discord app's local RPC, for the tests."""
import collections


class FakeDiscord:
    """The Discord app's side of its local RPC, enough for Islet. Used as the transport: calling it connects."""

    def __init__(self):
        self.inbox, self.sent = collections.deque(), []
        self.running, self.allow = True, True
        self.channel = None  # the voice channel the user is in
        self.settings, self.muted_before = {"mute": False, "deaf": False}, False
        self.rooms = {}  # voice channel id -> voice states, for channels the user is not in
        self.guilds = [{"id": "11", "name": "Clube dos Campeões"}, {"id": "12", "name": "<b>The Boys</b>"}]
        self.channels = {"11": [{"id": "21", "name": "geral", "type": 0}, {"id": "22", "name": "Sala", "type": 2},
                                {"id": "23", "name": "Textos", "type": 4}, {"id": "24", "name": "avisos", "type": 5}]}

    def __call__(self):
        from islet.discord_rpc import Closed
        if not self.running:
            raise Closed()
        self.inbox.clear()  # a new connection
        return self

    def cmds(self):
        return [d.get("cmd") for op, d in self.sent if op == 1]

    def change(self, **settings):
        """As Discord does: turning the sound off mutes the microphone too, and turning it on brings back what it was."""
        if settings.get("deaf") and not self.settings["deaf"]:
            self.muted_before = self.settings["mute"]
            settings.setdefault("mute", True)
        elif settings.get("deaf") is False and self.settings["deaf"]:
            settings.setdefault("mute", self.muted_before)
        self.settings.update(settings)
        self.emit("VOICE_SETTINGS_UPDATE", dict(self.settings))  # before the answer, as Discord sends it

    def emit(self, evt, data):
        self.inbox.append((1, {"cmd": "DISPATCH", "evt": evt, "data": data}))

    def send(self, op, data):
        self.sent.append((op, data))
        if op == 0:
            return self.inbox.append((1, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1}}))
        cmd, args = data["cmd"], data["args"]
        out, error = {}, None
        if cmd == "AUTHORIZE":
            out, error = ({"code": "code-1"}, None) if self.allow else (None, "OAuth2 Error: access_denied")
        elif cmd == "GET_GUILDS":
            out = {"guilds": self.guilds}
        elif cmd == "GET_CHANNELS":
            out = {"channels": self.channels.get(args["guild_id"], [])}
        elif cmd == "GET_VOICE_SETTINGS":
            out = dict(self.settings)
        elif cmd == "GET_CHANNEL":
            here = self.channel and self.channel["id"] == args["channel_id"]
            out = {"id": args["channel_id"], "voice_states": self.channel["voice_states"] if here else self.rooms.get(args["channel_id"], [])}
        elif cmd == "GET_SELECTED_VOICE_CHANNEL":
            out = self.channel
        elif cmd == "SELECT_VOICE_CHANNEL":
            self.channel = None if args["channel_id"] is None else {
                "id": args["channel_id"], "name": "Sala", "guild_id": "11",
                "voice_states": [{"nick": "Ana", "user": {"id": "1", "username": "ana"}, "voice_state": {"self_mute": True}},
                                 {"user": {"id": "2", "username": "bia", "global_name": "Bia"}, "voice_state": {}}]}
            self.emit("VOICE_CHANNEL_SELECT", {"channel_id": args["channel_id"]})
        elif cmd == "SET_VOICE_SETTINGS":
            self.change(**args)
            out = dict(self.settings)
        self.inbox.append((1, {"cmd": cmd, "nonce": data["nonce"], "evt": "ERROR" if error else None, "data": {"code": 5000, "message": error} if error else out}))

    def waiting(self):
        from islet.discord_rpc import Closed
        if not self.running:
            raise Closed()
        return bool(self.inbox)

    def read(self):
        return self.inbox.popleft()

    def close(self):
        pass
