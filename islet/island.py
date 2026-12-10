"""The always-on-top island on Linux: a transparent GTK window around one local web view.

The page is served from memory over a private `islet:` scheme and talks to Python
through WebKit's message handler, so the desktop side opens no network port at all.
"""
import json
import signal

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2  # noqa: E402

from . import apps_linux  # noqa: E402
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
        self.row, self.icons, self.picker, self.picker_names = [], {}, {}, {}  # apps in the row; key -> PNG; key -> id of apps the user may add
        self._load_row()
        screen = self.get_screen()
        screen.connect("monitors-changed", lambda *_: self.place())
        screen.connect("size-changed", lambda *_: self.place())
        self.connect("realize", lambda *_: self._shape([0, 0, 1, 1]))
        self.connect("destroy", Gtk.main_quit)
        self.place()
        self.view.load_uri("islet://app/desktop.html")
        self.show_all()

    def screens(self):
        """[{id, primary, rect, work}] of the connected screens. The id is the monitor's model and where it stands."""
        display, out = Gdk.Display.get_default(), []
        for i in range(display.get_n_monitors()):
            m = display.get_monitor(i)
            g, a = m.get_geometry(), m.get_workarea()  # the work area leaves room for a panel at the top
            out.append({"id": f"{m.get_model() or 'screen'}@{g.x},{g.y}", "primary": m.is_primary() or display.get_n_monitors() == 1,
                        "rect": [g.x, g.y, g.width, g.height], "work": [a.x, a.y, a.width, a.height]})
        return out

    def place(self):
        chosen = self.screen()
        if chosen:
            x, y, width, _ = chosen["work"]
            self.move(x + (width - WIDTH) // 2, y + self.top())

    def _shape(self, rect):
        """Only the island itself takes clicks; the rest of the window is see-through to them."""
        x, y, w, h = rect
        if self.get_window():
            self.get_window().input_shape_combine_region(cairo.Region(cairo.RectangleInt(x, y, w, h)), 0, 0)

    # -- the row of apps ----------------------------------------------------
    def _load_row(self):
        """The apps the user chose that are installed, with their icons. Missing ones are looked for again later."""
        apps = apps_linux.chosen(self.hub.config.get("apps"))
        for app in apps:
            k = apps_linux.key(app["id"])
            if k not in self.icons and (data := apps_linux.icon(app["id"])):
                self.icons[k] = data
        self.row = [{**app, "key": apps_linux.key(app["id"])} for app in apps if apps_linux.key(app["id"]) in self.icons]
        self.missing = len(self.row) < len(apps)

    def _public_row(self):
        return [{"key": a["key"], "name": a["name"], "kind": "claude" if a["key"] == "claude" else "app"} for a in self.row]

    def page(self, name):
        if name.startswith("app-"):
            k = name[4:]
            if k not in self.icons and k in self.picker:  # the list to choose from asks for its icons one by one
                self.icons[k] = apps_linux.icon(self.picker[k]) or b""
            data = self.icons.get(k)
            return ("image/png", data) if data else None
        return super().page(name)

    def _choices(self, reply):
        found = apps_linux.installed()
        self.picker = {apps_linux.key(a["id"]): a["id"] for a in found}
        self._call("reply", reply, {"chosen": [a["key"] for a in self.row], "max": apps_linux.MAX_APPS,
                                    "apps": [{"key": apps_linux.key(a["id"]), "name": a["name"]} for a in found if "islet" not in a["id"].lower()]})

    def _choose(self, keys):
        """Keep the apps in the order the page sends, but only ones it was offered or already had."""
        known = {a["key"]: a for a in self.row}
        out = []
        for k in keys[:apps_linux.MAX_APPS]:
            if k in known:
                out.append({"id": known[k]["id"], "name": known[k]["name"]})
            elif k in self.picker:
                out.append({"id": self.picker[k], "name": self.picker_names.get(k, "App")})
        self.hub.config.set("apps", out)
        self._load_row()
        self._call("apps", self._public_row())

    def receive(self, text):
        m = json.loads(text)
        if m["op"] == "app.back":
            apps_linux.go_back()
        elif m["op"] == "app.open":
            app = next((a for a in self.row if a["key"] == m.get("key")), None)
            if app:
                apps_linux.launch(app["id"])
        elif m["op"] == "apps.list":
            self._choices(m["reply"])
        elif m["op"] == "apps.set" and isinstance(m.get("keys"), list):
            self.picker_names = {str(k): str(v)[:80] for k, v in (m.get("names") or {}).items()}
            self._choose([str(k) for k in m["keys"]])
        else:
            super().receive(text)
            if m["op"] == "watch" and m["on"] and self.missing:
                self._load_row()  # an app may have been installed since
            if m["op"] in ("ready", "watch"):
                self._call("apps", self._public_row())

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
