"""The row of app icons on the island, on Linux: go back to the last app, or open one the user chose.

Apps are the ones in the applications menu (their .desktop files), and the icons come from the icon
theme, so no logo is shipped with Islet and an app that is not installed has no button.

WhatsApp has no Linux app, so its button opens Ferdium, which keeps WhatsApp inside it. The icon is
the theme's WhatsApp icon when there is one, and Ferdium's otherwise.

Windows are found and brought forward with libwnck (gir1.2-wnck-3.0). Without it, the way back does
nothing and an app button always starts the app, which brings an open window forward in most apps.
"""
import hashlib
import unicodedata

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, Gtk  # noqa: E402

try:
    gi.require_version("Wnck", "3.0")
    gi.require_version("GdkX11", "3.0")
    from gi.repository import GdkX11, Wnck  # noqa: E402
    Wnck.set_client_type(Wnck.ClientType.PAGER)  # so the window manager does what we ask, as for a taskbar
except (ImportError, ValueError):
    Wnck = None

FERDIUM = "org.ferdium.Ferdium.desktop"
WHATSAPP = "ferdium:whatsapp"  # not a .desktop file: WhatsApp inside Ferdium
# Apps Islet knows something about. Claude's button goes to the Claude app; any other app just opens.
KNOWN = {"com.anthropic.Claude.desktop": "claude", WHATSAPP: "whatsapp", "discord.desktop": "discord"}
# The row a new installation starts with. Apps that are not installed are left out by the island.
DEFAULT = [{"id": "com.anthropic.Claude.desktop", "name": "Claude"}, {"id": WHATSAPP, "name": "WhatsApp"},
           {"id": "discord.desktop", "name": "Discord"}]
MAX_APPS = 8  # what fits in one row
SIZE = 96


def key(app_id):
    """A short name for an app, safe in a web address."""
    return KNOWN.get(app_id) or "a" + hashlib.sha1(app_id.encode()).hexdigest()[:12]


def chosen(saved):
    """The apps the user wants in the row: [{id, name}], or the default before any choice."""
    if not isinstance(saved, list):
        return list(DEFAULT)
    out, seen = [], set()
    for app in saved:
        if isinstance(app, dict) and isinstance(app.get("id"), str) and isinstance(app.get("name"), str) and app["id"] not in seen:
            seen.add(app["id"])
            out.append({"id": app["id"][:300], "name": app["name"][:80]})
    return out[:MAX_APPS]


def _info(app_id):
    """The .desktop entry behind an app id, or None if it is not installed."""
    if app_id == WHATSAPP:
        app_id = FERDIUM
    try:
        return Gio.DesktopAppInfo.new(app_id)
    except TypeError:  # PyGObject turns "no such file" into None, older ones raise
        return None


def installed():
    """[{id, name}] of the apps in the applications menu, by name, with WhatsApp when Ferdium is there."""
    apps = {a.get_id(): a.get_display_name() for a in Gio.AppInfo.get_all() if a.should_show() and a.get_id()}
    if FERDIUM in apps:
        apps[WHATSAPP] = "WhatsApp"
    plain = lambda name: "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if not unicodedata.combining(c))  # noqa: E731
    return sorted(({"id": i, "name": n} for i, n in apps.items()), key=lambda a: plain(a["name"]))


def icon(app_id):
    """PNG of an installed app's icon, or None if it is not installed or has no icon."""
    info = _info(app_id)
    if not info:
        return None
    gicon = info.get_icon()
    if app_id == WHATSAPP:
        names = ["whatsapp"] + (list(gicon.get_names()) if isinstance(gicon, Gio.ThemedIcon) else [])
        gicon = Gio.ThemedIcon.new_from_names(names)
    if not gicon:
        return None
    found = Gtk.IconTheme.get_default().lookup_by_gicon(gicon, SIZE, Gtk.IconLookupFlags.FORCE_SIZE)
    try:
        ok, data = found.load_icon().save_to_bufferv("png", [], []) if found else (False, None)
    except gi.repository.GLib.Error:
        return None
    return bytes(data) if ok else None


def _now():
    return GdkX11.x11_get_server_time(Gdk.get_default_root_window())


def _windows():
    """The app windows, most recently used first, roughly what Alt+Tab lists."""
    screen = Wnck.Screen.get_default()
    screen.force_update()
    return [w for w in reversed(screen.get_windows_stacked() or [])
            if w.get_window_type() == Wnck.WindowType.NORMAL and not w.is_skip_tasklist()]


def choose_previous(windows, current):
    """First window of another app. `windows` is [(window, pid)], most recently used first."""
    return next((window for window, pid in windows if pid != current), None)


def go_back():
    """Bring forward the app used before the one in front."""
    if not Wnck:
        return
    screen = Wnck.Screen.get_default()
    screen.force_update()
    active = screen.get_active_window()
    window = choose_previous([(w, w.get_pid()) for w in _windows()], active.get_pid() if active else 0)
    if window:
        window.activate(_now())


def _window_of(info):
    """An open window of the app, matched by the window class its .desktop file names."""
    wanted = {n.lower() for n in (info.get_startup_wm_class(), info.get_id().removesuffix(".desktop")) if n}
    for window in _windows():
        names = {(n or "").lower() for n in (window.get_class_group_name(), window.get_class_instance_name())}
        if wanted & names:
            return window
    return None


def launch(app_id):
    """Bring the app's window forward, or start it."""
    info = _info(app_id)
    if not info:
        return
    window = _window_of(info) if Wnck else None
    if window:
        if window.get_workspace() and not window.is_on_workspace(window.get_screen().get_active_workspace()):
            window.get_workspace().activate(_now())
        window.activate(_now())
        return
    info.launch([], Gdk.Display.get_default().get_app_launch_context())
