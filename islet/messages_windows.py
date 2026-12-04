"""WhatsApp and Discord messages, read from the notifications Windows already shows.

Off until the user turns it on. Nothing is stored, sent to the phone or fetched from either
service, and only these two apps' notifications are kept. Windows offers no way to answer a
message from here, so a click opens the app.
"""
import ctypes
import os
import threading
import unicodedata

from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds, ToastNotificationManager, ToastNotificationMode
from winrt.windows.ui.notifications.management import UserNotificationListener, UserNotificationListenerAccessStatus as Access

# Start of the app's Windows id -> our name for it
APPS = {"5319275a.whatsappdesktop_": "whatsapp", "com.squirrel.discord.": "discord"}
KEEP = 20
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
        self.app_ids = {}
        self.kick = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="messages").start()

    def turn(self, on):
        self.config.set("messages", {"on": bool(on)})
        self.kick.set()

    def _loop(self):
        while True:
            on = self.config.get("messages")["on"]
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
        items = []
        for key, app_id, texts, at in found:
            app = which(app_id)
            texts = [t for t in texts if t and t.strip()]
            if app and texts:
                self.app_ids[app] = app_id
                items.append({"id": f"{key}-{at:.0f}", "app": app, "who": clean(texts[0], 80), "text": clean(" ".join(texts[1:]), 300), "at": at})
        items.sort(key=lambda m: -m["at"])
        return {"on": True, "allowed": True, "ready": True, "quiet": quiet(), "items": items[:KEEP]}

    @staticmethod
    def _fetch():
        """[(id, app id, texts, time)] of these two apps' notifications, or None without permission."""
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

    def open(self, app):
        if app in self.app_ids:
            os.startfile(rf"shell:AppsFolder\{self.app_ids[app]}")

    @staticmethod
    def open_settings():
        os.startfile("ms-settings:privacy-notifications")
