"""Now playing, through MPRIS: the D-Bus interface Linux media players share."""
import os
from urllib.parse import unquote, urlparse

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from .describe import IMAGES  # noqa: E402

PREFIX, PATH = "org.mpris.MediaPlayer2.", "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
ACTIONS = {"toggle": "PlayPause", "next": "Next", "previous": "Previous"}


class Media:
    def __init__(self):
        self.bus = None
        self.current = None   # bus name
        self.art_path = None

    def _call(self, name, path, iface, method, args=None, reply=None):
        if self.bus is None:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        return self.bus.call_sync(name, path, iface, method, args, reply and GLib.VariantType(reply),
                                  Gio.DBusCallFlags.NO_AUTO_START, 800, None)

    def read(self):
        try:
            names = self._call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", None, "(as)").unpack()[0]
        except GLib.Error:
            return None
        found = []
        for name in names:
            if not name.startswith(PREFIX):
                continue
            try:
                p = self._call(name, PATH, "org.freedesktop.DBus.Properties", "GetAll", GLib.Variant("(s)", (PLAYER,)), "(a{sv})").unpack()[0]
            except GLib.Error:
                continue
            meta = p.get("Metadata") or {}
            if p.get("PlaybackStatus") in ("Playing", "Paused") and meta.get("xesam:title"):
                found.append((p["PlaybackStatus"] != "Playing", name != self.current, name, p, meta))
        if not found:
            self.current = self.art_path = None
            return None
        paused, _, name, p, meta = min(found, key=lambda f: f[:3])
        self.current = name
        artist = meta.get("xesam:artist") or ""
        self.art_path = self._art(meta.get("mpris:artUrl"))
        return {"title": str(meta["xesam:title"])[:200], "artist": (", ".join(artist) if isinstance(artist, list) else str(artist))[:200],
                "playing": not paused, "next": bool(p.get("CanGoNext")), "previous": bool(p.get("CanGoPrevious")),
                "art": str(abs(hash((self.art_path, meta["xesam:title"])))) if self.art_path else None,
                "canOpen": True}

    @staticmethod
    def _art(url):
        # Only covers the player already saved locally; remote ones would make a web request.
        u = urlparse(url or "")
        path = unquote(u.path)
        return path if u.scheme == "file" and os.path.isfile(path) else None

    def art(self):
        """(type, bytes) of the current cover, or None. Only real image files qualify."""
        try:
            if os.path.getsize(self.art_path) > 5_000_000:
                return None
            with open(self.art_path, "rb") as f:
                data = f.read()
        except (OSError, TypeError):
            return None
        kind = next((t for magic, t in IMAGES.items() if data.startswith(magic)), None)
        return (kind, data) if kind else None

    def open(self):
        """Ask the player to come forward (MPRIS Raise). Returns what went wrong, or None."""
        try:
            if self.current:
                self._call(self.current, PATH, "org.mpris.MediaPlayer2", "Raise")
                return None
        except GLib.Error:
            pass
        return "The player did not come forward."

    def control(self, action):
        if self.current and action in ACTIONS:
            try:
                self._call(self.current, PATH, PLAYER, ACTIONS[action])
            except GLib.Error:
                pass
