"""What the island's page and Python say to each other, whichever window shows the page."""
import json
import threading
import webbrowser

from . import network, paths

WIDTH, HEIGHT = 660, 690
TYPES = {"html": "text/html", "css": "text/css", "js": "text/javascript"}
PAGE_FILES = {"desktop.html", "desktop.css", "desktop.js", "base.css", "core.js"}


class Bridge:
    """Mixed into the window. It must provide _later, _after, _evaluate, _shape, _focus, _copy and _quit."""

    def connect_hub(self, hub):
        self.hub = hub
        self.ready = self.watching = False
        self.queued = set()
        self.code = None
        hub.store.listeners.append(lambda: self.push("agents"))
        hub.status_listeners.append(lambda: self.push("status"))
        hub.phone_listeners.append(lambda: self.push("phone"))
        if hub.messages:
            hub.messages.listeners.append(lambda: self.push("messages"))
        if hub.gemini:
            hub.gemini.listeners.append(lambda: self.push("gemini"))
        if hub.discord:
            hub.discord.listeners.append(lambda: self.push("discord"))

    def top(self):
        value = self.hub.config.get("top")
        return min(max(value, 0), 300) if isinstance(value, int) else 0

    def page(self, name):
        """(type, bytes) of something the page may load, or None."""
        if name in PAGE_FILES:
            return TYPES[name.rsplit(".", 1)[-1]], (paths.WEB / name).read_bytes()
        return self.hub.media.art() if name == "art" else None

    def push(self, kind):
        """Send a fresh snapshot to the page. Safe from any thread; bursts collapse into one."""
        if kind not in self.queued:
            self.queued.add(kind)
            self._later(self._push, kind)

    def _push(self, kind):
        self.queued.discard(kind)
        if self.ready:
            data = {"agents": self.hub.agents, "status": lambda: self.hub.status, "phone": self._phone, "messages": lambda: self.hub.messages.state,
                    "gemini": lambda: self.hub.gemini.state(), "discord": lambda: self.hub.discord.state()}[kind]()
            self._call(kind, data)

    def _call(self, name, *args):
        self._evaluate(f"window.islet.{name}({', '.join(json.dumps(a) for a in args)})")

    def _phone(self):
        info = {**self.hub.phone_info, "devices": self.hub.pairing.public(), "networks": []}
        if info["mode"] == "off":
            info["networks"] = network.candidates()
        elif info.get("url") and self.code and self.hub.pairing.code == self.code:
            import qrcode
            q = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
            # After '#', so the code never appears in a request line.
            q.add_data(f"{info['url']}#{self.code}")
            q.make(fit=True)
            info.update(code=self.code, qr=["".join("1" if c else "0" for c in row) for row in q.get_matrix()])
        return info

    # -- messages from the page ---------------------------------------------
    def receive(self, text):
        m = json.loads(text)
        op, hub = m["op"], self.hub
        if op == "ready":
            self.ready = True
            for kind in ("agents", "status", "phone", *(["messages"] if hub.messages else []), *(["gemini"] if hub.gemini else []), *(["discord"] if hub.discord else [])):
                self.push(kind)
        elif op == "shape":
            self._shape(m["rect"])
        elif op == "watch":
            if m["on"] != self.watching:
                self.watching = m["on"]
                hub.watch(1 if m["on"] else -1)
        elif op == "focus":
            self._focus(m["on"])
        elif op == "decide":
            self._call("reply", m["reply"], hub.decide(m["id"], m["decision"], "island", m.get("answers")))
        elif op == "quit":
            self._quit()
        elif op == "session.reply":
            self._call("reply", m["reply"], hub.reply(m["id"], m["text"]))
        elif op == "copy":
            self._copy(m["text"])
        elif op == "messages.turn":
            hub.messages.turn(m["on"])
        elif op == "messages.settings":
            hub.messages.open_settings()
        elif op == "gemini.new":
            hub.gemini.start_over()
        elif op == "gemini.forget":
            hub.gemini.forget_key()
        elif op == "discord.turn":
            hub.discord.turn(m["on"])
        elif op == "discord.forget":
            hub.discord.forget()
        elif op == "discord.retry":
            hub.discord.retry()
        elif op == "discord.guild":
            hub.discord.pick_guild(m["id"])
        elif op == "discord.join":
            hub.discord.join(m["id"])
        elif op == "discord.leave":
            hub.discord.leave()
        elif op == "discord.toggle":
            hub.discord.toggle(m["what"])
        elif op == "phone.look":
            self.push("phone")
        elif op == "phone.code":
            self.code = hub.pairing.new_code()[0]
            self.push("phone")
            self._after(301, lambda: self.push("phone"))
        elif op == "phone.revoke":
            hub.pairing.revoke(m["id"])
            self.push("phone")
        elif op in ("phone.on", "phone.off", "media", "media.open", "weather", "messages.open", "messages.reply", "messages.dismiss", "session.open", "gemini.ask", "gemini.key", "gemini.page",
                    "discord.setup", "discord.portal", "discord.open"):
            if op.endswith(".open"):
                self._before_opening()  # the keyboard goes to the window we open, not back to the last one
            threading.Thread(target=self._slow, args=(op, m), daemon=True).start()

    def _before_opening(self):
        """Windows only lets the program in front bring another one forward (island_windows does that)."""
        self.before = None

    def _slow(self, op, m):
        if op == "media.open":
            self._later(self._call, "reply", m["reply"], self.hub.media.open())
        elif op == "media":
            self.hub.media.control(m["action"])
            self.hub.kick.set()
        elif op == "messages.open":
            self.hub.messages.open(m["id"])
        elif op == "messages.dismiss":
            self.hub.messages.dismiss(m["id"])
        elif op == "messages.reply":
            self._later(self._call, "reply", m["reply"], self.hub.messages.reply(m["id"], m["text"]))
        elif op == "gemini.ask":
            self.hub.gemini.ask(m["text"])
        elif op == "gemini.key":
            self._later(self._call, "reply", m["reply"], self.hub.gemini.save_key(m["key"]))
        elif op == "gemini.page":
            from . import gemini
            webbrowser.open(gemini.KEY_PAGE)
        elif op == "discord.setup":
            self._later(self._call, "reply", m["reply"], self.hub.discord.setup(m["id"], m["secret"]))
        elif op == "discord.portal":
            from . import discord_rpc
            webbrowser.open(discord_rpc.PORTAL)
        elif op == "discord.open":
            from . import discord_rpc
            discord_rpc.open_link(self.hub.discord.link(str(m["id"])))
        elif op == "session.open":
            self._later(self._call, "reply", m["reply"], self.hub.open_session(m["id"]))
        elif op == "weather":
            self._later(self._call, "reply", m["reply"], self.hub.set_city(m["city"]))
        else:
            self.hub.set_phone(m["mode"] if op == "phone.on" else "off", m.get("iface"))
            self.push("phone")
