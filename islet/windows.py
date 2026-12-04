"""Small things Windows does its own way: starting at login, PATH, and finding windows."""
import ctypes
import os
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
_u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
_u.IsWindowVisible.argtypes = _u.IsIconic.argtypes = _u.SetForegroundWindow.argtypes = _u.GetWindowTextLengthW.argtypes = [w.HWND]
_u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
_k.OpenProcess.argtypes, _k.OpenProcess.restype = [w.DWORD, w.BOOL, w.DWORD], w.HANDLE
_k.CloseHandle.argtypes = [w.HANDLE]
_k.GetApplicationUserModelId.argtypes = [w.HANDLE, ctypes.POINTER(w.UINT), w.LPWSTR]
_k.GetShortPathNameW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD]


def quit_running(wait=8):
    """Close the running island. True when none is left, nor the web view processes it started."""
    import psutil
    end, processes = time.time() + wait, set()
    while hwnd := _u.FindWindowW(WINDOW_CLASS, None):
        pid = w.DWORD()
        _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            island = psutil.Process(pid.value)
            processes |= {island, *island.children(recursive=True)}
        except psutil.Error:
            pass
        _u.PostMessageW(hwnd, 0x10, 0, 0)  # WM_CLOSE
        if time.time() > end:
            return False
        time.sleep(0.2)
    return not psutil.wait_procs(processes, timeout=wait)[1]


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
    if value.endswith(";"):
        return f"{value}{folder};"  # so that taking it out again leaves the text exactly as it was
    return f"{value};{folder}" if value else str(folder)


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


def _store_app(pid):
    """App id of a process that came from a package, such as the Claude app, or None."""
    process = _k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        size, buf = w.UINT(256), ctypes.create_unicode_buffer(256)
        return buf.value if _k.GetApplicationUserModelId(process, ctypes.byref(size), buf) == 0 else None
    finally:
        _k.CloseHandle(process)


def windows_by_process():
    found = {}

    def each(hwnd, _):
        if _u.IsWindowVisible(hwnd) and _u.GetWindowTextLengthW(hwnd):
            pid = w.DWORD()
            _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.setdefault(pid.value, hwnd)
        return True
    _u.EnumWindows(ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(each), 0)
    return found


def show_window(hwnd):
    if _u.IsIconic(hwnd):
        _u.ShowWindow(hwnd, 9)  # SW_RESTORE
    _u.SetForegroundWindow(hwnd)


def show_process(pid):
    """Bring forward the window an agent lives in: its app, terminal or editor. False if there is none."""
    import psutil
    windows = windows_by_process()
    try:
        p = psutil.Process(pid)
        for _ in range(10):
            if p is None or p.name().lower() == "explorer.exe":
                return False
            app = _store_app(p.pid) if p.name().lower() == "claude.exe" else None
            if app:
                os.startfile(rf"shell:AppsFolder\{app}")  # also works while it is hidden in the tray
                return True
            if hwnd := windows.get(p.pid):
                show_window(hwnd)
                return True
            p = p.parent()
    except psutil.Error:
        pass
    return False
