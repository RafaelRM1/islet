"""The always-on-top island: a transparent GTK window around one local web view.

The page is served from memory over a private `islet:` scheme and talks to Python
through WebKit's message handler, so the desktop side opens no network port at all.
"""
import json
import threading

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2  # noqa: E402

from . import network, paths  # noqa: E402

WIDTH, HEIGHT = 660, 690
TYPES = {"html": "text/html", "css": "text/css", "js": "text/javascript"}
PAGE_FILES = {"desktop.html", "desktop.css", "desktop.js", "base.css", "core.js"}
CSP = "default-src 'none'; script-src islet:; style-src islet:; img-src islet:"


class Island(Gtk.Window):
    def __init__(self, hub):
        super().__init__(title="Islet", type=Gtk.WindowType.TOPLEVEL)
        self.hub = hub
        self.ready = self.watching = False
        self.queued = set()
        self.code = None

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
        manager.connect("script-message-received::islet", self._message)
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

        hub.store.listeners.append(lambda: self.push("agents"))
        hub.status_listeners.append(lambda: self.push("status"))
        hub.phone_listeners.append(lambda: self.push("phone"))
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
        self.move(area.x + (area.width - WIDTH) // 2, area.y)

    def _shape(self, rect):
        """Only the island itself takes clicks; the rest of the window is see-through to them."""
        x, y, w, h = rect
        if self.get_window():
            self.get_window().input_shape_combine_region(cairo.Region(cairo.RectangleInt(x, y, w, h)), 0, 0)

    # -- page ---------------------------------------------------------------
    def _serve(self, request):
        name = request.get_path().lstrip("/")
        if name in PAGE_FILES:
            data, kind = (paths.WEB / name).read_bytes(), TYPES[name.rsplit(".", 1)[-1]]
        elif name == "art" and (art := self.hub.media.art()):
            kind, data = art
        else:
            return request.finish_error(GLib.Error.new_literal(Gio.io_error_quark(), "Not found", Gio.IOErrorEnum.NOT_FOUND))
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

    def push(self, kind):
        """Send a fresh snapshot to the page. Safe from any thread; bursts collapse into one."""
        if kind not in self.queued:
            self.queued.add(kind)
            GLib.idle_add(self._push, kind)

    def _push(self, kind):
        self.queued.discard(kind)
        if self.ready:
            data = self.hub.agents() if kind == "agents" else self.hub.status if kind == "status" else self._phone()
            self._call(kind, data)
        return False

    def _call(self, name, *args):
        script = f"window.islet.{name}({', '.join(json.dumps(a) for a in args)})"
        self.view.evaluate_javascript(script, -1, None, None, None, None)

    def _phone(self):
        info = {**self.hub.phone_info, "devices": self.hub.pairing.public(), "networks": []}
        if info["mode"] == "off":
            info["networks"] = network.candidates()
        elif info.get("url") and self.code and self.hub.pairing.code == self.code:
            import qrcode
            q = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
            # After '#', so the code never appears in a request line.
            q.add_data(f"{info['url']}#{self.code}")
            q.make(fit=True)
            info.update(code=self.code, qr=["".join("1" if c else "0" for c in row) for row in q.get_matrix()])
        return info

    # -- messages from the page ---------------------------------------------
    def _message(self, _manager, result):
        m = json.loads(result.get_js_value().to_string())
        op, hub = m["op"], self.hub
        if op == "ready":
            self.ready = True
            for kind in ("agents", "status", "phone"):
                self.push(kind)
        elif op == "shape":
            self._shape(m["rect"])
        elif op == "watch":
            if m["on"] != self.watching:
                self.watching = m["on"]
                hub.watch(1 if m["on"] else -1)
        elif op == "focus":
            self.set_accept_focus(m["on"])
            if m["on"]:
                self.present_with_time(Gtk.get_current_event_time())
                self.view.grab_focus()
        elif op == "decide":
            self._call("reply", m["reply"], hub.decide(m["id"], m["decision"], "island"))
        elif op == "quit":
            Gtk.main_quit()
        elif op == "phone.look":
            self.push("phone")
        elif op == "phone.code":
            self.code = hub.pairing.new_code()[0]
            self.push("phone")
            GLib.timeout_add_seconds(301, lambda: self.push("phone"))
        elif op == "phone.revoke":
            hub.pairing.revoke(m["id"])
            self.push("phone")
        elif op in ("phone.on", "phone.off", "media", "weather"):
            threading.Thread(target=self._slow, args=(op, m), daemon=True).start()

    def _slow(self, op, m):
        if op == "media":
            self.hub.media.control(m["action"])
            self.hub.kick.set()
        elif op == "weather":
            GLib.idle_add(self._call, "reply", m["reply"], self.hub.set_city(m["city"]))
        else:
            self.hub.set_phone(m["mode"] if op == "phone.on" else "off", m.get("iface"))
            self.push("phone")


def run(hub):
    GLib.set_prgname("islet")
    Island(hub)
    Gtk.main()
