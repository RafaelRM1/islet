"""WhatsApp, Discord and Gemini messages, read from the notifications Windows already shows.

Off until the user turns it on. A message stays on the island, in memory, until the user closes,
opens or answers it, even when its notification is gone. Nothing is written to disk, sent to the phone or fetched from either
service, and only these apps' notifications are kept. A reply goes out through the
notification's own reply box, so only where the app offers one: WhatsApp does, Discord does not.
"""
import ctypes
import os
import threading
import time
import unicodedata

from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds, ToastNotificationManager, ToastNotificationMode
from winrt.windows.ui.notifications.management import UserNotificationListener, UserNotificationListenerAccessStatus as Access

from . import toast_windows as toast

# Start of the app's Windows id -> our name for it
APPS = {"5319275a.whatsappdesktop_": "whatsapp", "com.squirrel.discord.": "discord", "com.google.gemini.windows": "gemini"}
KEEP = 20
REMEMBER = 12 * 3600  # seconds a message can still be answered after its notification is gone
MAX_REPLY = 4000
ACCEPTS_NOTIFICATIONS = 5


def which(app_id):
    return next((name for start, name in APPS.items() if app_id.lower().startswith(start)), None)


def clean(text, limit):
    """One line, without control characters or the ones that reorder text. Emoji stay whole."""
    text = "".join(" " if c.isspace() else c for c in text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cc" and not ("‪" <= c <= "‮" or "⁦" <= c <= "⁩"))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def quiet():
    """True while Windows itself holds back banners: full screen, presenting, do not disturb."""
    state = ctypes.c_int()
    if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value != ACCEPTS_NOTIFICATIONS:
        return True
    try:
        return ToastNotificationManager.get_default().notification_mode != ToastNotificationMode.UNRESTRICTED
    except (OSError, AttributeError):  # before Windows 11 22H2
        return False


class Messages:
    def __init__(self, config):
        self.config = config
        self.listeners = []
        self.state = {"on": False, "allowed": True, "ready": False, "quiet": False, "items": []}
        self.lock = threading.Lock()
        self.kept = {}     # message id -> what the page shows
        self.closed = set()  # ids the user is done with, while Windows still lists them
        self.targets = {}  # message id -> (notification id, toast.Target, last seen)
        self.kick = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="messages").start()

    def turn(self, on):
        self.config.set("messages", {"on": bool(on)})
        self.kick.set()

    def _loop(self):
        while True:
            on = self.config.get("messages")["on"]
            if not on:
                with self.lock:
                    self.kept, self.targets = {}, {}
            state = self._read() if on else {"on": False, "allowed": True, "ready": False, "quiet": False, "items": []}
            if state != self.state:
                self.state = state
                for fn in list(self.listeners):
                    fn()
            # Windows only tells store apps about new notifications, so look once a second.
            self.kick.wait(1 if on else None)
            self.kick.clear()

    def _read(self):
        try:
            found = self._fetch()
        except OSError:  # the notification service restarts now and then
            return {**self.state, "on": True}
        if found is None:
            return {"on": True, "allowed": False, "ready": False, "quiet": False, "items": []}
        now, listed = time.time(), set()
        with self.lock:
            for key, app_id, texts, at in found:
                app = which(app_id)
                texts = [t for t in texts if t and t.strip()]
                if not app or not texts:
                    continue
                mid = f"{key}-{at:.0f}"
                listed.add(mid)
                if mid in self.closed or mid in self.kept:
                    continue
                item = {"id": mid, "app": app, "who": clean(texts[0], 80), "text": clean(" ".join(texts[1:]), 2000), "at": at}
                # Some apps post the same message again under another number.
                if any(all(item[k] == m[k] for k in ("app", "who", "text")) and abs(at - m["at"]) < 5 for m in self.kept.values()):
                    continue
                target = self._target(key, app_id)
                self.targets[mid] = (key, target, now)
                self.kept[mid] = {**item, "canReply": bool(target.reply)}
            self.closed &= listed
            items = sorted(self.kept.values(), key=lambda m: -m["at"])[:KEEP]
            self.kept = {m["id"]: m for m in items}
            # What was closed can still be open on the page for a while.
            self.targets = {m: t for m, t in self.targets.items() if m in self.kept or now - t[2] < REMEMBER}
            # Still listed by Windows but pushed out by newer ones: not news when there is room again.
            self.closed |= listed - set(self.kept)
        return {"on": True, "allowed": True, "ready": True, "quiet": quiet(), "items": items}

    @staticmethod
    def _fetch():
        """[(id, app id, texts, time)] of these apps' notifications, or None without permission."""
        listener = UserNotificationListener.current
        if listener.get_access_status() != Access.ALLOWED:
            return None
        out = []
        for n in listener.get_notifications_async(NotificationKinds.TOAST).get():
            try:
                app_id = n.app_info.app_user_model_id
                if not which(app_id):
                    continue  # other apps' texts are never read
                binding = n.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
                texts = [t.text for t in binding.get_text_elements()] if binding else []
                out.append((n.id, app_id, texts, n.creation_time.timestamp()))
            except (OSError, AttributeError):  # dismissed while we looked, or from an app Windows cannot name
                continue
        return out

    _target = staticmethod(toast.find)

    def open(self, mid):
        if mid in self.targets:
            toast.open_app(self.targets[mid][1])
            self.dismiss(mid)

    def dismiss(self, mid):
        """Forget a message, and take its notification away from Windows too."""
        with self.lock:
            if mid not in self.targets:
                return
            if self.kept.pop(mid, None):
                self.closed.add(mid)
        try:
            UserNotificationListener.current.remove_notification(self.targets[mid][0])
        except OSError:  # already gone
            pass
        self.kick.set()

    def reply(self, mid, text):
        """Hand the user's text to the app. Returns what went wrong, or None."""
        text = text.strip()
        key, target, _ = self.targets.get(mid, (None, None, None))
        if not target or not target.reply:
            return "This message cannot be answered from here. Open the app instead."
        if not 0 < len(text) <= MAX_REPLY:
            return f"Write between 1 and {MAX_REPLY} characters."
        try:
            toast.send_reply(target, text)
        except OSError:
            return "The app did not take the reply. Open it and check before sending again."
        self.targets[mid] = (key, toast.Target(target.app_id, target.launch), time.time())  # one reply per notification
        self.dismiss(mid)
        return None

    @staticmethod
    def open_settings():
        os.startfile("ms-settings:privacy-notifications")
