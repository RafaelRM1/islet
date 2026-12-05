"""The row of app icons on the island: go back to the last app, or open one the user chose.

The icons are the ones Windows shows for the installed apps, so no logo is shipped with Islet
and an app that is not installed has no button.
"""
import ctypes
import hashlib
import json
import os
import struct
import subprocess
import unicodedata
import uuid
import zlib
from ctypes import wintypes as w

# Apps Islet knows something about. Gemini's button opens a conversation on the island, and Claude's
# goes to the window of the latest session; any other app just opens.
KNOWN = {"Claude_pzs8sxrjxfjjc!Claude": "claude", "com.google.gemini.windows": "gemini", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App": "whatsapp",
         "com.squirrel.Discord.Discord": "discord", "D5EA27B7.Duolingo-LearnLanguagesforFree_yx6k7tf7xvsea!App": "duolingo"}
# The row a new installation starts with. The user adds and removes apps on the island.
DEFAULT = [{"id": "Claude_pzs8sxrjxfjjc!Claude", "name": "Claude"}, {"id": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", "name": "WhatsApp"},
           {"id": "com.squirrel.Discord.Discord", "name": "Discord"}]
MAX_APPS = 8  # what fits in one row
IMAGE_FACTORY = "bcc18b79-ba16-442f-80c4-8a59c30c463b"  # IShellItemImageFactory
ICON_ONLY = 4
SIZE = 96
GA_ROOTOWNER, GWL_EXSTYLE, EX_TOPMOST, EX_TOOLWINDOW, CLOAKED = 3, -20, 0x8, 0x80, 14
SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

_u = ctypes.WinDLL("user32")
_g = ctypes.WinDLL("gdi32")
_ole = ctypes.OleDLL("ole32")
_shell = ctypes.OleDLL("shell32")
_dwm = ctypes.WinDLL("dwmapi")
_u.GetAncestor.argtypes, _u.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
_u.GetWindowLongPtrW.argtypes, _u.GetWindowLongPtrW.restype = [w.HWND, ctypes.c_int], ctypes.c_ssize_t
_u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
_u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
_u.IsWindowVisible.argtypes = _u.GetWindowTextLengthW.argtypes = [w.HWND]
_u.GetDC.argtypes, _u.GetDC.restype, _u.ReleaseDC.argtypes = [w.HWND], w.HDC, [w.HWND, w.HDC]
_g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, w.LPVOID, w.LPVOID, w.UINT]
_g.DeleteObject.argtypes = [w.HANDLE]
_g.GetObjectW.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID]
_dwm.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, w.LPVOID, w.DWORD]


class _Bitmap(ctypes.Structure):
    _fields_ = [("type", w.LONG), ("width", w.LONG), ("height", w.LONG), ("stride", w.LONG), ("planes", w.WORD), ("bits", w.WORD), ("data", w.LPVOID)]


def png(width, height, rgba):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")


def _pixels(bitmap):
    info = _Bitmap()
    _g.GetObjectW(bitmap, ctypes.sizeof(info), ctypes.byref(info))
    width, height = info.width, abs(info.height)
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    data = (ctypes.c_ubyte * (width * height * 4))()
    dc = _u.GetDC(None)
    try:
        if not _g.GetDIBits(dc, bitmap, 0, height, data, ctypes.create_string_buffer(header, 48), 0):
            raise OSError("no pixels")
    finally:
        _u.ReleaseDC(None, dc)
    out = bytearray(data)
    out[0::4], out[2::4] = out[2::4], out[0::4]  # BGRA to RGBA
    for i in range(0, len(out), 4):  # Windows multiplies the colours by their opacity; PNG does not
        a = out[i + 3]
        if 0 < a < 255:
            for c in range(i, i + 3):
                out[c] = min(255, out[c] * 255 // a)
    return width, height, bytes(out)


def icon(app_id):
    """PNG of an installed app's icon, or None if it is not installed."""
    item = ctypes.c_void_p()
    try:
        _shell.SHCreateItemFromParsingName(ctypes.c_wchar_p(rf"shell:AppsFolder\{app_id}"), None,
                                           (ctypes.c_char * 16).from_buffer_copy(uuid.UUID(IMAGE_FACTORY).bytes_le), ctypes.byref(item))
    except OSError:
        return None
    table = ctypes.cast(ctypes.cast(item, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    try:
        bitmap = w.HBITMAP()
        ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, w.SIZE, ctypes.c_int, ctypes.POINTER(w.HBITMAP))(table[3])(
            item, w.SIZE(SIZE, SIZE), ICON_ONLY, ctypes.byref(bitmap))
        try:
            return png(*_pixels(bitmap))
        finally:
            _g.DeleteObject(bitmap)
    except OSError:
        return None
    finally:
        ctypes.WINFUNCTYPE(w.ULONG, ctypes.c_void_p)(table[2])(item)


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


def installed():
    """[{id, name}] of the apps in the Start menu, by name. Asks Windows the way the Start menu does."""
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, timeout=30,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
        rows = json.loads(out.decode("utf-8", "replace") or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    rows = [rows] if isinstance(rows, dict) else rows
    apps = {r["AppID"]: r["Name"] for r in rows if isinstance(r, dict) and r.get("AppID") and r.get("Name")}
    plain = lambda name: "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if not unicodedata.combining(c))  # noqa: E731
    return sorted(({"id": i, "name": n} for i, n in apps.items()), key=lambda a: plain(a["name"]))  # "água" with the a's


def _pid(hwnd):
    pid = w.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _is_app(hwnd):
    """Roughly what Alt+Tab lists."""
    if not _u.IsWindowVisible(hwnd) or not _u.GetWindowTextLengthW(hwnd) or _u.GetAncestor(hwnd, GA_ROOTOWNER) != hwnd:
        return False
    if _u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & (EX_TOOLWINDOW | EX_TOPMOST):
        return False
    cloaked, name = w.DWORD(), ctypes.create_unicode_buffer(64)
    _dwm.DwmGetWindowAttribute(hwnd, CLOAKED, ctypes.byref(cloaked), 4)
    _u.GetClassNameW(hwnd, name, 64)
    return not cloaked.value and name.value not in SHELL


def choose_previous(windows, current):
    """First window of another app. `windows` is [(hwnd, pid)], most recently used first."""
    return next((hwnd for hwnd, pid in windows if pid != current), None)


def previous_window(current):
    """The app used before the one in window `current`. Windows keeps them stacked in that order."""
    found = []

    def each(hwnd, _):
        if _is_app(hwnd):
            found.append((hwnd, _pid(hwnd)))
        return True
    _u.EnumWindows(ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(each), 0)
    return choose_previous([f for f in found if f[1] != os.getpid()], _pid(current) if current else 0)


def launch(app_id):
    os.startfile(rf"shell:AppsFolder\{app_id}")
