"""Now playing, through the media sessions behind Windows' own volume flyout."""
from winrt.windows.media.control import (
    GlobalSystemMediaTransportControlsSessionManager as Manager, GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
from winrt.windows.storage.streams import Buffer, InputStreamOptions

from .describe import IMAGES

MAX_ART = 5_000_000


class Media:
    def __init__(self):
        self.manager = None
        self.current = None   # session shown on the island
        self.title = None
        self.cover = None     # (key, (type, bytes) or None)

    def read(self):
        try:
            if self.manager is None:
                self.manager = Manager.request_async().get()
            return self._read()
        except OSError:  # a player closing while we look
            self.current = None
            return None

    def _read(self):
        found, before = [], self.current and self.current.source_app_user_model_id
        for s in self.manager.get_sessions():
            info = s.get_playback_info()
            if info is None or info.playback_status not in (Status.PLAYING, Status.PAUSED):
                continue
            try:
                p = s.try_get_media_properties_async().get()
            except OSError:
                continue
            if p and p.title:
                found.append((info.playback_status != Status.PLAYING, s.source_app_user_model_id != before, s, p, info.controls))
        if not found:
            self.current = self.cover = None
            return None
        paused, _, s, p, controls = min(found, key=lambda f: f[:2])
        self.current, self.title = s, p.title
        key = (s.source_app_user_model_id, p.title, p.artist, p.thumbnail is not None)
        if self.cover is None or self.cover[0] != key:
            self.cover = (key, self._art(p.thumbnail))
        return {"title": p.title[:200], "artist": p.artist[:200], "playing": not paused,
                "next": bool(controls.is_next_enabled), "previous": bool(controls.is_previous_enabled),
                "art": str(abs(hash(key))) if self.cover[1] else None, "canOpen": True}

    @staticmethod
    def _art(thumbnail):
        if thumbnail is None:
            return None
        try:
            with thumbnail.open_read_async().get() as stream:
                size = stream.size
                if not 0 < size <= MAX_ART:
                    return None
                data = bytes(stream.read_async(Buffer(size), size, InputStreamOptions.NONE).get())
        except OSError:
            return None
        kind = next((t for magic, t in IMAGES.items() if data.startswith(magic)), None)
        return (kind, data) if kind else None

    def art(self):
        """(type, bytes) of the current cover, or None. Only real image files qualify."""
        cover = self.cover
        return cover[1] if cover else None

    def open(self):
        """Bring forward the window or browser tab that plays it. Returns what went wrong, or None."""
        from .playing_windows import show
        s = self.current
        return show(s.source_app_user_model_id if s else None, self.title)

    def control(self, action):
        s = self.current
        try:
            if s and action == "toggle":
                s.try_toggle_play_pause_async().get()
            elif s and action == "next":
                s.try_skip_next_async().get()
            elif s and action == "previous":
                s.try_skip_previous_async().get()
        except OSError:
            pass
