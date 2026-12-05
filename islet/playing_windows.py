"""Bring forward the window, and the browser tab, that is playing what the island shows.

Windows says which app plays, but not which page. A browser tab is found by its title through
UI Automation, the interface screen readers use, and selected the way a click would select it.
"""
import ctypes
import os
import unicodedata
from ctypes import wintypes as w

import psutil

from . import windows

# App ids Windows gives media sessions of desktop browsers, and their programs.
PROGRAMS = {"brave": "brave.exe", "msedge": "msedge.exe", "chrome": "chrome.exe", "opera": "opera.exe", "vivaldi": "vivaldi.exe",
            "firefox": "firefox.exe", "308046b0af4a39cb": "firefox.exe", "spotify": "spotify.exe"}
BROWSERS = {"brave.exe", "msedge.exe", "chrome.exe", "opera.exe", "vivaldi.exe", "firefox.exe"}
_u = ctypes.WinDLL("user32")
_u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
_automation = None


def _same(text):
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split())


def _program(app_id):
    key = app_id.split("!")[0].split("_")[0].split(".")[0].casefold()
    return PROGRAMS.get(key) or (key + ".exe")


def _windows(program):
    """{window: program} for visible windows of `program`, or of any browser if none."""
    found = {}
    for pid, hwnd in windows.windows_by_process().items():
        try:
            name = psutil.Process(pid).name().casefold()
        except psutil.Error:
            continue
        found.setdefault(name, []).append(hwnd)
    return found.get(program) or [h for name in BROWSERS for h in found.get(name, [])]


def _title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    _u.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def _uia():
    global _automation
    if _automation is None:
        import clr  # .NET is already running in the island
        for name in ("UIAutomationClient", "UIAutomationTypes"):
            clr.AddReference(f"{name}, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
        from System.Windows.Automation import AutomationElement, ControlType, PropertyCondition, SelectionItemPattern, TreeScope
        _automation = (AutomationElement, ControlType, PropertyCondition, SelectionItemPattern, TreeScope)
    return _automation


def _select_tab(hwnd, title):
    """Select the tab whose name holds `title`. True if there was one."""
    from System import IntPtr
    element, kinds, condition, selection, scope = _uia()
    tabs = element.FromHandle(IntPtr(hwnd)).FindAll(scope.Descendants, condition(element.ControlTypeProperty, kinds.TabItem))
    for tab in tabs:
        if title in _same(tab.Current.Name):
            tab.GetCurrentPattern(selection.Pattern).Select()
            return True
    return False


def show(app_id, title):
    """Bring forward what plays. Returns what went wrong, or None."""
    if not app_id:
        return "Nothing is playing."
    wanted = _same(title)[:60]
    candidates = _windows(_program(app_id))
    # The tab is already the one showing in its window.
    for hwnd in candidates:
        if wanted and wanted in _same(_title(hwnd)):
            windows.show_window(hwnd)
            return None
    for hwnd in candidates:
        try:
            if wanted and _select_tab(hwnd, wanted):
                windows.show_window(hwnd)
                return None
        except Exception:  # a window that closed, or one that does not answer UI Automation
            continue
    if "!" in app_id:  # an app from the Store
        os.startfile(rf"shell:AppsFolder\{app_id}")
        return None
    if candidates:
        windows.show_window(candidates[0])
        return None
    return "Islet could not find where this is playing."
