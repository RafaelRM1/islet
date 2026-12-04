"""Small things Windows does its own way: starting at login, PATH, and closing the running island."""
import ctypes
import time
import winreg
from ctypes import wintypes as w

WINDOW_CLASS = "IsletIsland"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"

_u = ctypes.WinDLL("user32", use_last_error=True)
_k = ctypes.WinDLL("kernel32", use_last_error=True)
_u.FindWindowW.argtypes, _u.FindWindowW.restype = [w.LPCWSTR, w.LPCWSTR], w.HWND
_u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
_u.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPCWSTR, w.UINT, w.UINT, w.LPVOID]
_k.GetShortPathNameW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD]


def quit_running(wait=8):
    """Close the running island. True when none is left."""
    end = time.time() + wait
    while hwnd := _u.FindWindowW(WINDOW_CLASS, None):
        _u.PostMessageW(hwnd, 0x10, 0, 0)  # WM_CLOSE
        if time.time() > end:
            return False
        time.sleep(0.2)
    return True


def command_path(path):
    """`path` in a form that cmd, PowerShell and bash all run without quotes, where that exists."""
    text = str(path)
    if " " in text:
        buf = ctypes.create_unicode_buffer(1024)
        if _k.GetShortPathNameW(text, buf, len(buf)) and " " not in buf.value:
            return buf.value
        return f'"{text}"'
    return text


def autostart(program):
    """Start `program` at login, or stop doing that when it is None."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if program:
            winreg.SetValueEx(key, "Islet", 0, winreg.REG_SZ, f'"{program}"')
        else:
            try:
                winreg.DeleteValue(key, "Islet")
            except FileNotFoundError:
                pass


def changed_path(value, folder, present):
    """The PATH text `value` with `folder` added or removed and everything else as it was."""
    same = lambda p: p.strip().rstrip("\\").lower() == str(folder).rstrip("\\").lower()  # noqa: E731
    parts = value.split(";") if value else []
    if not present:
        return ";".join(p for p in parts if not same(p))
    if any(same(p) for p in parts):
        return value
    return f"{value.rstrip(';')};{folder}" if value else str(folder)


def user_path(folder, present):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        after = changed_path(value, folder, present)
        if after == value:
            return
        winreg.SetValueEx(key, "Path", 0, kind, after)
    _u.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 0x2, 2000, None)  # so new terminals see it
