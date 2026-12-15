"""The always-on-top island on Windows: a bare transparent window around one WebView2.

The page is answered from memory for an address that does not exist (`.invalid` never
resolves), so here too the desktop side opens no network port.
"""
import collections
import ctypes
import importlib.util
import json
import platform
import sys
import threading
from ctypes import wintypes as w
from pathlib import Path

from . import apps_windows, paths, windows
from .bridge import HEIGHT, WIDTH, Bridge
from .windows import WINDOW_CLASS

ORIGIN = "https://islet.invalid/"
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'"
# The page is local, so the engine has no reason to talk to anyone.
BROWSER_ARGUMENTS = "--disable-background-networking --disable-component-update --disable-domain-reliability --no-pings"

WM_CLOSE, WM_ERASEBKGND, WM_MOUSEACTIVATE, WM_SETTINGCHANGE, WM_DISPLAYCHANGE, WM_ENDSESSION, WM_DPICHANGED, WM_CALL = \
    0x10, 0x14, 0x21, 0x1A, 0x7E, 0x16, 0x2E0, 0x8001
WS_POPUP = 0x80000000
# Topmost, out of the taskbar, never activated, and drawn only by the web view (so it can be see-through).
EX_TOPMOST, EX_TOOLWINDOW, EX_NOACTIVATE, EX_NOREDIRECTIONBITMAP = 0x8, 0x80, 0x08000000, 0x00200000
GWL_EXSTYLE, HWND_TOPMOST, MA_NOACTIVATE = -20, -1, 3
WM_HOTKEY, HOTKEY_ID = 0x312, 1
# Ctrl+Alt+I, from any program: the island slides up out of the screen, and back.
HOTKEY_MODS, HOTKEY_KEY, HOTKEY_NAME = 0x1 | 0x2 | 0x4000, 0x49, "Ctrl+Alt+I"  # MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, the I key
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40

ctypes.windll.ole32.CoInitializeEx(None, 2)  # WebView2 needs a single-threaded apartment, set before .NET starts
from clr_loader import get_netfx  # noqa: E402
from pythonnet import set_runtime  # noqa: E402

set_runtime(get_netfx())  # .NET Framework 4.8 is part of Windows 11
import clr  # noqa: E402


def _webview2():
    """Folder with Microsoft's WebView2 libraries, which the pywebview package carries."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "webview2"
    return Path(next(iter(importlib.util.find_spec("webview").submodule_search_locations))) / "lib"


clr.AddReference("System.Drawing")
clr.AddReference("System.Windows.Forms")
clr.AddReference(str(_webview2() / "Microsoft.Web.WebView2.Core.dll"))
from Microsoft.Web.WebView2.Core import (  # noqa: E402
    CoreWebView2Environment, CoreWebView2EnvironmentOptions, CoreWebView2MoveFocusReason, CoreWebView2ProcessFailedKind, CoreWebView2WebResourceContext)
from System import Action, Array, Byte, IntPtr  # noqa: E402
from System.Drawing import Color, Rectangle  # noqa: E402
from System.IO import MemoryStream  # noqa: E402
from System.Threading import SynchronizationContext  # noqa: E402
from System.Windows.Forms import Clipboard, WindowsFormsSynchronizationContext  # noqa: E402

_u = ctypes.WinDLL("user32", use_last_error=True)
_g = ctypes.WinDLL("gdi32")
_k = ctypes.WinDLL("kernel32", use_last_error=True)
_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_u.DefWindowProcW.argtypes, _u.DefWindowProcW.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], ctypes.c_ssize_t
_u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
_u.CreateWindowExW.restype = _u.GetForegroundWindow.restype = w.HWND
_u.SetWindowPos.argtypes = [w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT]
_u.SetWindowRgn.argtypes = [w.HWND, w.HRGN, w.BOOL]
_u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
_u.SetForegroundWindow.argtypes = _u.IsWindow.argtypes = _u.DestroyWindow.argtypes = _u.GetDpiForWindow.argtypes = [w.HWND]
_u.GetWindowLongPtrW.argtypes, _u.GetWindowLongPtrW.restype = [w.HWND, ctypes.c_int], ctypes.c_ssize_t
_u.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
_g.CreateRectRgn.restype = w.HRGN
_k.GetModuleHandleW.argtypes, _k.GetModuleHandleW.restype = [w.LPCWSTR], w.HMODULE


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT), ("flags", w.DWORD), ("device", w.WCHAR * 32)]


_EACH_MONITOR = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
_u.EnumDisplayMonitors.argtypes = [w.HDC, ctypes.POINTER(w.RECT), _EACH_MONITOR, w.LPARAM]
_u.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(_MonitorInfo)]


def screens():
    """[{id, primary, rect, work}] of the connected screens, in pixels of the whole desktop. The id is
    Windows' name for the display (\\\\.\\DISPLAY2), which stays the same while it stays connected."""
    out = []

    def each(monitor, _dc, _rect, _data):
        info = _MonitorInfo()
        info.size = ctypes.sizeof(info)
        if _u.GetMonitorInfoW(monitor, ctypes.byref(info)):
            box = lambda r: [r.left, r.top, r.right - r.left, r.bottom - r.top]  # noqa: E731
            out.append({"id": info.device, "primary": bool(info.flags & 1), "rect": box(info.monitor), "work": box(info.work)})
        return True
    _u.EnumDisplayMonitors(None, None, _EACH_MONITOR(each), 0)
    return out


class _WindowClass(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("proc", _PROC), ("class_extra", ctypes.c_int), ("window_extra", ctypes.c_int), ("instance", w.HINSTANCE),
                ("icon", w.HICON), ("cursor", w.HANDLE), ("background", w.HBRUSH), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]


class Island(Bridge):
    def __init__(self, hub):
        self.hwnd = None
        self.calls = collections.deque()  # the hub may have news before there is a window
        self.connect_hub(hub)
        self.controller = self.view = self.env = None
        self.error = None
        self.rect = [0, 0, 1, 1]
        self.before = None      # window that had the keyboard before we borrowed it
        self.lent = None        # the same, while an app we opened may still come forward
        self.proc = _PROC(self._window_proc)  # Windows keeps only the address, so this must stay alive
        instance = _k.GetModuleHandleW(None)
        window_class = _WindowClass(proc=self.proc, instance=instance, name=WINDOW_CLASS)
        if not _u.RegisterClassW(ctypes.byref(window_class)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = _u.CreateWindowExW(EX_TOPMOST | EX_TOOLWINDOW | EX_NOACTIVATE | EX_NOREDIRECTIONBITMAP, WINDOW_CLASS, "Islet", WS_POPUP,
                                       0, 0, WIDTH, HEIGHT, None, None, instance, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.row, self.icons, self.picker, self.picker_names = [], {}, {}, {}  # apps in the row; key -> PNG; key -> id of apps the user may add
        self._load_row()
        # Fails when another program, or another Islet, has these keys already. Settings says so.
        self.hotkey = HOTKEY_NAME if _u.RegisterHotKey(self.hwnd, HOTKEY_ID, HOTKEY_MODS, HOTKEY_KEY) else None
        self._shape(self.rect)
        self.place()
        # Without this, .NET finishes asynchronous calls on other threads, where WebView2 refuses to work.
        SynchronizationContext.SetSynchronizationContext(WindowsFormsSynchronizationContext())
        CoreWebView2Environment.SetLoaderDllFolderPath(str(self._loader()))
        folder = paths.private_dir(paths.STATE / "webview")
        options = CoreWebView2EnvironmentOptions()
        options.AdditionalBrowserArguments = BROWSER_ARGUMENTS
        self._then(CoreWebView2Environment.CreateAsync(None, str(folder), options), self._have_env)

    @staticmethod
    def _loader():
        arch = "arm64" if platform.machine() == "ARM64" and "ARM64" in sys.version else "x64"
        return _webview2() / "runtimes" / f"win-{arch}" / "native"

    # -- starting the web view ----------------------------------------------
    def _then(self, task, fn):
        def done():
            try:
                fn(task.GetAwaiter().GetResult())
            except Exception as e:  # nothing above us would report it
                self.error = e
                _u.PostQuitMessage(1)
        task.GetAwaiter().OnCompleted(Action(done))

    def _have_env(self, env):
        self.env = env
        options = env.CreateCoreWebView2ControllerOptions()
        options.IsInPrivateModeEnabled = True
        self._then(env.CreateCoreWebView2ControllerAsync(IntPtr(self.hwnd), options), self._have_controller)

    def _have_controller(self, controller):
        self.controller, self.view = controller, controller.CoreWebView2
        controller.DefaultBackgroundColor = Color.FromArgb(0, 0, 0, 0)
        settings = self.view.Settings
        for name in ("AreDevToolsEnabled", "AreDefaultContextMenusEnabled", "AreBrowserAcceleratorKeysEnabled", "AreDefaultScriptDialogsEnabled",
                     "AreHostObjectsAllowed", "IsStatusBarEnabled", "IsZoomControlEnabled", "IsPinchZoomEnabled", "IsSwipeNavigationEnabled",
                     "IsGeneralAutofillEnabled", "IsPasswordAutosaveEnabled", "IsReputationCheckingRequired"):
            setattr(settings, name, False)
        self.view.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All)
        self.view.WebResourceRequested += self._serve
        self.view.WebMessageReceived += lambda _s, e: self.receive(e.TryGetWebMessageAsString())
        self.view.NavigationStarting += self._policy
        self.view.NewWindowRequested += lambda _s, e: setattr(e, "Handled", True)
        self.view.ProcessFailed += self._failed
        self.place()
        controller.IsVisible = True
        _u.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.view.Navigate(ORIGIN + "desktop.html")

    def _serve(self, _sender, e):
        uri = e.Request.Uri
        found = self.page(uri[len(ORIGIN):].partition("?")[0]) if uri.startswith(ORIGIN) else None
        if not found:
            e.Response = self.env.CreateWebResourceResponse(None, 404, "Not Found", "")
            return
        kind, data = found
        e.Response = self.env.CreateWebResourceResponse(MemoryStream(Array[Byte](data)), 200, "OK",
                                                        f"Content-Type: {kind}\r\nCache-Control: no-store\r\nContent-Security-Policy: {CSP}")

    @staticmethod
    def _policy(_sender, e):
        if not e.Uri.startswith(ORIGIN):
            e.Cancel = True

    def _failed(self, _sender, e):
        if e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited:
            self.error = RuntimeError("The WebView2 browser process stopped")
            _u.PostQuitMessage(1)
        elif e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited:
            self.ready = False
            self.view.Reload()

    # -- the window ---------------------------------------------------------
    def _scale(self):
        return _u.GetDpiForWindow(self.hwnd) / 96

    def screens(self):
        return screens()

    def place(self):
        chosen = self.screen()
        if chosen:
            left, top, wide, _ = chosen["work"]  # without the taskbar
        else:
            area = w.RECT()
            _u.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)  # the main screen without its taskbar
            left, top, wide = area.left, area.top, area.right - area.left
        for _ in range(2):  # moving to a screen with another scale changes our size
            scale = self._scale()
            width, height = round(WIDTH * scale), round(HEIGHT * scale)
            _u.SetWindowPos(self.hwnd, HWND_TOPMOST, left + (wide - width) // 2, top + round(self.top() * scale), width, height, SWP_NOACTIVATE)
        if self.controller:
            self.controller.Bounds = Rectangle(0, 0, width, height)
        self._shape(self.rect)

    def _shape(self, rect):
        """Only the island itself exists; clicks anywhere else reach the windows below."""
        self.rect = rect
        x, y, width, height = rect
        s = self._scale()
        region = _g.CreateRectRgn(int(x * s), int(y * s), round((x + width) * s), round((y + height) * s))
        _u.SetWindowRgn(self.hwnd, region, True)  # the system owns the region from here on

    def _focus(self, on):
        """Take the keyboard only while the user types a city, and give it back after."""
        style = _u.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        if on:
            front = _u.GetForegroundWindow()
            if front != self.hwnd:
                self.before = front
            elif self.lent:
                self.before, self.lent = self.lent, None
            if front == self.hwnd and not style & EX_NOACTIVATE:
                return  # it already has the keyboard; moving the focus again would take it from the text box
            _u.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, style & ~EX_NOACTIVATE)
            _u.SetForegroundWindow(self.hwnd)
            self.controller.MoveFocus(CoreWebView2MoveFocusReason.Programmatic)
        else:
            _u.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, style | EX_NOACTIVATE)
            if self.before and _u.GetForegroundWindow() == self.hwnd and _u.IsWindow(self.before):
                _u.SetForegroundWindow(self.before)
            self.before = None

    def _window_proc(self, hwnd, message, wparam, lparam):
        if message == WM_CALL:
            while self.calls:
                fn, args = self.calls.popleft()
                fn(*args)
            return 0
        if message == WM_ERASEBKGND:
            return 1
        if message == WM_HOTKEY and wparam == HOTKEY_ID:
            self.toggle_gone()
            return 0
        if message == WM_MOUSEACTIVATE and _u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & EX_NOACTIVATE:
            return MA_NOACTIVATE
        if message in (WM_DISPLAYCHANGE, WM_DPICHANGED) or (message == WM_SETTINGCHANGE and wparam == 0x2F):  # SPI_SETWORKAREA
            self._later(self.place)
            return 0
        if message == WM_CLOSE or (message == WM_ENDSESSION and wparam):
            _u.PostQuitMessage(0)
            return 0
        return _u.DefWindowProcW(hwnd, message, wparam, lparam)

    # -- the row of apps ----------------------------------------------------
    def _load_row(self):
        """The apps the user chose that are installed, with their icons. Missing ones are looked for again later."""
        apps = apps_windows.chosen(self.hub.config.get("apps"))
        for app in apps:
            k = apps_windows.key(app["id"])
            if k not in self.icons and (data := apps_windows.icon(app["id"])):
                self.icons[k] = data
        self.row = [{**app, "key": apps_windows.key(app["id"])} for app in apps if apps_windows.key(app["id"]) in self.icons]
        self.missing = len(self.row) < len(apps)

    def _public_row(self):
        kinds = {"claude": "claude", "gemini": "gemini"}
        return [{"key": a["key"], "name": a["name"], "kind": kinds.get(a["key"], "app")} for a in self.row]

    def page(self, name):
        if name.startswith("app-"):
            k = name[4:]
            if k not in self.icons and k in self.picker:  # the list to choose from asks for its icons one by one
                self.icons[k] = apps_windows.icon(self.picker[k]) or b""
            data = self.icons.get(k)
            return ("image/png", data) if data else None
        return super().page(name)

    def _choices(self, reply):
        def work():
            found = apps_windows.installed()
            ours = {a["id"] for a in self.row}

            def done():
                self.picker = {apps_windows.key(a["id"]): a["id"] for a in found}
                self._call("reply", reply, {"chosen": [a["key"] for a in self.row], "max": apps_windows.MAX_APPS,
                                            "apps": [{"key": apps_windows.key(a["id"]), "name": a["name"]} for a in found if "islet" not in a["id"].lower() or a["id"] in ours]})
            self._later(done)
        threading.Thread(target=work, daemon=True).start()

    def _choose(self, keys):
        """Keep the apps in the order the page sends, but only ones it was offered or already had."""
        known = {a["key"]: a for a in self.row}
        names = self.picker
        out = []
        for k in keys[:apps_windows.MAX_APPS]:
            if k in known:
                out.append({"id": known[k]["id"], "name": known[k]["name"]})
            elif k in names:
                out.append({"id": names[k], "name": self.picker_names.get(k, "App")})
        self.hub.config.set("apps", out)
        self._load_row()
        self._call("apps", self._public_row())

    def receive(self, text):
        m = json.loads(text)
        if m["op"] == "app.back":
            self._go(apps_windows.previous_window(_u.GetForegroundWindow()))
        elif m["op"] == "app.open":
            app = next((a for a in self.row if a["key"] == m.get("key")), None)
            if app:
                self._open_app(app)
        elif m["op"] == "apps.list":
            self._choices(m["reply"])
        elif m["op"] == "apps.set" and isinstance(m.get("keys"), list):
            self.picker_names = {str(k): str(v)[:80] for k, v in (m.get("names") or {}).items()}
            self._choose([str(k) for k in m["keys"]])
        else:
            super().receive(text)
            if m["op"] == "watch" and m["on"] and self.missing:
                # Right after signing in, Windows may not know every app yet. One may also be new.
                self._load_row()
            if m["op"] in ("ready", "watch"):
                self._call("apps", self._public_row())

    def _borrow_front(self):
        """Windows only lets the program in front bring another one forward, so be it for a moment.
        If nothing has come forward soon after, the keyboard goes back to where it was."""
        self._focus(True)
        self.lent, self.before = self.before, None

        def give_back():
            window, self.lent = self.lent, None
            if window and _u.GetForegroundWindow() == self.hwnd and _u.IsWindow(window):
                _u.SetForegroundWindow(window)
        self._after(2, lambda: self._later(give_back))

    def _before_opening(self):
        self._borrow_front()

    def _go(self, hwnd):
        if hwnd:
            self._borrow_front()
            windows.show_window(hwnd)

    def _open_app(self, app):
        self._borrow_front()
        # Claude Code may be running in a terminal: then that window is the one to show.
        live = [s for s in self.hub.store.sessions.values() if s.agent == "claude" and s.proc and not s.ended] if app["key"] == "claude" else []
        if not live or not windows.show_process(max(live, key=lambda s: s.updated).proc[0]):
            apps_windows.launch(app["id"])

    # -- what Bridge needs --------------------------------------------------
    def _later(self, fn, *args):
        self.calls.append((fn, args))
        if self.hwnd:
            _u.PostMessageW(self.hwnd, WM_CALL, 0, 0)

    def _after(self, seconds, fn):
        timer = threading.Timer(seconds, fn)
        timer.daemon = True
        timer.start()

    def _evaluate(self, script, done=None):
        task = self.view.ExecuteScriptAsync(script)
        if done:
            self._then(task, lambda result: done(json.loads(result)))

    def _copy(self, text):
        try:
            Clipboard.SetText(text)
        except Exception:  # another program is holding the clipboard
            pass

    def _quit(self):
        _u.PostQuitMessage(0)

    def loop(self):
        message = w.MSG()
        while _u.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            _u.TranslateMessage(ctypes.byref(message))
            _u.DispatchMessageW(ctypes.byref(message))
        if self.hotkey:
            _u.UnregisterHotKey(self.hwnd, HOTKEY_ID)
        if self.controller:
            self.controller.Close()
        _u.DestroyWindow(self.hwnd)
        if self.error:
            raise RuntimeError(f"The island could not be shown: {self.error}")


def run(hub):
    Island(hub).loop()


ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # sharp on every screen
