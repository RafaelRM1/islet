"""The always-on-top island on Linux: a transparent GTK window around one local web view.

The page is served from memory over a private `islet:` scheme and talks to Python
through WebKit's message handler, so the desktop side opens no network port at all.
"""
import signal

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2  # noqa: E402

from .bridge import HEIGHT, WIDTH, Bridge  # noqa: E402

CSP = "default-src 'none'; script-src islet:; style-src islet:; img-src islet:"


class Island(Bridge, Gtk.Window):
    def __init__(self, hub):
        super().__init__(title="Islet", type=Gtk.WindowType.TOPLEVEL)
        self.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_keep_above(True)
        self.stick()
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        # Never takes the keyboard by itself: text you are typing elsewhere cannot answer a request.
        self.set_accept_focus(False)
        self.set_app_paintable(True)
        self.set_default_size(WIDTH, HEIGHT)
        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)

        context = WebKit2.WebContext.new_ephemeral()
        context.register_uri_scheme("islet", self._serve)
        context.get_security_manager().register_uri_scheme_as_secure("islet")
        manager = WebKit2.UserContentManager()
        manager.register_script_message_handler("islet")
        manager.connect("script-message-received::islet", lambda _m, r: self.receive(r.get_js_value().to_string()))
        self.view = WebKit2.WebView(web_context=context, user_content_manager=manager)
        settings = self.view.get_settings()
        settings.set_enable_developer_extras(False)
        settings.set_enable_back_forward_navigation_gestures(False)
        self.view.set_background_color(Gdk.RGBA(0, 0, 0, 0))
        self.view.connect("context-menu", lambda *_: True)
        self.view.connect("decide-policy", self._policy)
        self.view.connect("web-process-terminated", lambda *_: self.view.reload())
        self.view.set_size_request(WIDTH, HEIGHT)
        self.add(self.view)

        self.connect_hub(hub)
        screen = self.get_screen()
        screen.connect("monitors-changed", lambda *_: self.place())
        screen.connect("size-changed", lambda *_: self.place())
        self.connect("realize", lambda *_: self._shape([0, 0, 1, 1]))
        self.connect("destroy", Gtk.main_quit)
        self.place()
        self.view.load_uri("islet://app/desktop.html")
        self.show_all()

    def place(self):
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        area = monitor.get_workarea()  # leaves room for a panel at the top
        self.move(area.x + (area.width - WIDTH) // 2, area.y + self.top())

    def _shape(self, rect):
        """Only the island itself takes clicks; the rest of the window is see-through to them."""
        x, y, w, h = rect
        if self.get_window():
            self.get_window().input_shape_combine_region(cairo.Region(cairo.RectangleInt(x, y, w, h)), 0, 0)

    # -- page ---------------------------------------------------------------
    def _serve(self, request):
        found = self.page(request.get_path().lstrip("/"))
        if not found:
            return request.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), "Not found", Gio.IOErrorEnum.NOT_FOUND))
        kind, data = found
        response = WebKit2.URISchemeResponse.new(Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data)), len(data))
        response.set_content_type(kind)
        from_headers = gi.repository.Soup.MessageHeaders.new(gi.repository.Soup.MessageHeadersType.RESPONSE)
        from_headers.append("Content-Security-Policy", CSP)
        response.set_http_headers(from_headers)
        request.finish_with_response(response)

    def _policy(self, _view, decision, kind):
        if kind == WebKit2.PolicyDecisionType.RESPONSE:
            return False
        uri = decision.get_navigation_action().get_request().get_uri()
        if not uri.startswith("islet://app/"):
            decision.ignore()
            return True
        return False

    # -- what Bridge needs --------------------------------------------------
    def _later(self, fn, *args):
        GLib.idle_add(lambda: (fn(*args), False)[1])

    def _after(self, seconds, fn):
        GLib.timeout_add_seconds(seconds, lambda: (fn(), False)[1])

    def _evaluate(self, script):
        self.view.evaluate_javascript(script, -1, None, None, None, None)

    def _focus(self, on):
        self.set_accept_focus(on)
        if on:
            self.present_with_time(Gtk.get_current_event_time())
            self.view.grab_focus()

    def _copy(self, text):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)

    def _quit(self):
        Gtk.main_quit()


def run(hub):
    GLib.set_prgname("islet")
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda *_: Gtk.main_quit())
    Island(hub)
    Gtk.main()
