"""WhatsApp and Discord messages on Linux, read from the notifications the desktop already shows.

WhatsApp has no Linux app, so it is read from Ferdium, which keeps it inside. Apps show notifications
by calling org.freedesktop.Notifications on the session bus; Islet listens to those calls as a bus
monitor, which any program of the same user may do, and keeps only these apps' ones.

Off until the user turns it on. A message stays on the island, in memory, until the user closes or
opens it. Nothing is written to disk, sent to the phone or fetched from either service. Desktop
notifications have no reply box, so a click opens the app to answer there.
"""
import html
import re
import threading
import time
import unicodedata

from gi.repository import Gio, GLib

KEEP = 20
MATCH = "type='method_call',interface='org.freedesktop.Notifications',member='Notify'"
TAG = re.compile(r"<[^>]*>")


def which(app_name, hints):
    """Our name for the app behind a notification, or None for any other app."""
    names = f"{app_name} {hints.get('desktop-entry', '')}".lower()
    if "ferdium" in names:
        return "whatsapp"
    if "discord" in names:
        return "discord"
    return None


def clean(text, limit):
    """One line of plain text: no markup, control characters or the ones that reorder text. Emoji stay whole."""
    text = html.unescape(TAG.sub("", text))
    text = "".join(" " if c.isspace() else c for c in text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cc" and not ("‪" <= c <= "‮" or "⁦" <= c <= "⁩"))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def quiet():
    """True while the desktop itself holds back notifications (Cinnamon's do not disturb)."""
    schema = Gio.SettingsSchemaSource.get_default().lookup("org.cinnamon.desktop.notifications", True)
    return bool(schema) and not Gio.Settings.new("org.cinnamon.desktop.notifications").get_boolean("display-notifications")


class Messages:
    def __init__(self, config):
        self.config = config
        self.listeners = []
        self.state = {"on": False, "allowed": True, "ready": False, "quiet": False, "items": []}
        self.lock = threading.Lock()
        self.kept = {}  # message id -> what the page shows
        self.count = 0
        self.bus = None  # the monitoring connection while messages are on

    def start(self):
        self._apply()

    def turn(self, on):
        self.config.set("messages", {"on": bool(on)})
        self._apply()

    def _apply(self):
        on = self.config.get("messages")["on"]
        allowed = True
        if on and not self.bus:
            try:
                self.bus = self._monitor()
            except GLib.Error:
                allowed = False
        elif not on and self.bus:
            self.bus.close(None, None, None)
            self.bus = None
        with self.lock:
            if not on:
                self.kept = {}
        self._publish(on=on, allowed=allowed)

    def _monitor(self):
        address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
        bus = Gio.DBusConnection.new_for_address_sync(
            address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.Monitoring", "BecomeMonitor",
                      GLib.Variant("(asu)", ([MATCH], 0)), None, Gio.DBusCallFlags.NONE, -1, None)
        bus.add_filter(self._seen)
        return bus

    def _seen(self, _bus, message, _incoming):
        """Called on GDBus's own thread for every Notify call on the bus."""
        if message.get_member() == "Notify" and message.get_signature() == "susssasa{sv}i":
            app_name, _, _, summary, body, _, hints, _ = message.get_body().unpack()
            self.add(which(app_name, hints), summary, body)
        return None  # a monitor only watches; nothing goes anywhere

    def add(self, app, summary, body, at=None):
        """Keep one notification of a known app. Returns whether it was new."""
        if not app:
            return False  # other apps' texts are never kept
        who, text = clean(summary or "", 80), clean(body or "", 2000)
        if not who and not text:
            return False
        at = at or time.time()
        with self.lock:
            # Apps post the same message again now and then, for example when it is read elsewhere.
            if any(m["app"] == app and m["who"] == who and m["text"] == text and abs(at - m["at"]) < 5 for m in self.kept.values()):
                return False
            self.count += 1
            mid = f"n{self.count}"
            self.kept[mid] = {"id": mid, "app": app, "who": who or text, "text": text if who else "", "at": at, "canReply": False}
            self.kept = {m["id"]: m for m in sorted(self.kept.values(), key=lambda m: -m["at"])[:KEEP]}
        self._publish()
        return True

    def _publish(self, on=None, allowed=None):
        on = self.state["on"] if on is None else on
        allowed = self.state["allowed"] if allowed is None else allowed
        with self.lock:
            items = sorted(self.kept.values(), key=lambda m: -m["at"])
        state = {"on": on, "allowed": allowed, "ready": on and allowed, "quiet": quiet() if on else False, "items": items if on else []}
        if state != self.state:
            self.state = state
            for fn in list(self.listeners):
                fn()

    def open(self, mid):
        message = self.kept.get(mid)
        if message:
            from . import apps_linux
            app_id = apps_linux.WHATSAPP if message["app"] == "whatsapp" else "discord.desktop"
            GLib.idle_add(lambda: (apps_linux.launch(app_id), False)[1])  # windows are handled on the GTK thread
            self.dismiss(mid)

    def dismiss(self, mid):
        with self.lock:
            gone = self.kept.pop(mid, None)
        if gone:
            self._publish()

    def reply(self, mid, text):
        return "This message cannot be answered from here. Open the app instead."

    @staticmethod
    def open_settings():
        Gio.AppInfo.create_from_commandline("cinnamon-settings notifications", None, Gio.AppInfoCreateFlags.NONE).launch([], None)
