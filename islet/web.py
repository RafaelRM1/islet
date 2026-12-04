"""The server a paired iPhone talks to. Listens on one private address, or not at all."""
import json
import socket
import ssl
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import certs, network, paths

# Public files: the app shell, which holds no data until a device token is presented.
STATIC = {
    "/": ("phone.html", "text/html; charset=utf-8"),
    "/phone.css": ("phone.css", "text/css"),
    "/base.css": ("base.css", "text/css"),
    "/phone.js": ("phone.js", "text/javascript"),
    "/core.js": ("core.js", "text/javascript"),
    "/icon.png": ("icon.png", "image/png"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
MAX_CONNECTIONS = 32
MAX_BODY = 16384


class Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    request_queue_size = 16

    def __init__(self, address, iface, handler, tls):
        self.tls = tls
        self.iface = iface
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, handler)

    def server_bind(self):
        # Only packets that really arrive on this interface. Without it, a neighbour on
        # the LAN could reach the tunnel's address, where the app speaks plain HTTP.
        if paths.WINDOWS:
            # Windows already drops packets that arrive on another interface (its "strong host"
            # model). There, SO_REUSEADDR would let another program take over the port.
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.iface.encode())
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)
        self.server_name, self.server_port = self.server_address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(15)
            if self.tls:
                # Handshake here, not in the accept loop, so a stalled client blocks nobody else.
                request = self.tls.wrap_socket(request, server_side=True)
            super().process_request_thread(request, client_address)
        except OSError:
            self.shutdown_request(request)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # dropped connections are normal on a phone


class PhoneServer:
    def __init__(self, hub, where, port):
        self.hub, self.iface, self.ip, self.port = hub, where["iface"], where["ip"], port
        self.secure = where["mode"] == "lan"   # tunnels already encrypt
        self.name = network.local_name() if self.secure else None
        self.fingerprint = self.ca = tls = None
        if self.secure:
            chain, key, self.ca, self.fingerprint = certs.ensure(self.ip, self.name)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(chain, key)
        self.hosts = {f"{h}:{port}" for h in (self.ip, self.name) if h}
        self.cond = threading.Condition()
        self.version = {"agents": 0, "status": 0}
        self.open = True
        self.http = Server((self.ip, port), self.iface, type("Handler", (Handler,), {"app": self}), tls)
        self.on_agents, self.on_status = lambda: self._bump("agents"), lambda: self._bump("status")

    def start(self):
        self.hub.store.listeners.append(self.on_agents)
        self.hub.status_listeners.append(self.on_status)
        threading.Thread(target=self.http.serve_forever, daemon=True, name="phone").start()

    def stop(self):
        self.hub.store.listeners.remove(self.on_agents)
        self.hub.status_listeners.remove(self.on_status)
        self.open = False
        with self.cond:
            self.cond.notify_all()
        self.http.shutdown()
        self.http.server_close()

    def _bump(self, kind):
        with self.cond:
            self.version[kind] += 1
            self.cond.notify_all()

    def info(self):
        scheme = "https" if self.secure else "http"
        return {"url": f"{scheme}://{self.name or self.ip}:{self.port}/", "ipUrl": f"{scheme}://{self.ip}:{self.port}/",
                "secure": self.secure, "fingerprint": self.fingerprint}


class Handler(BaseHTTPRequestHandler):
    app = None
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "islet", ""

    def log_message(self, *args):
        pass

    # -- helpers ------------------------------------------------------------
    def reply(self, status, body=b"", kind="application/json", headers=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(status)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), *headers):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def device(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("islet")
        except CookieError:
            cookie = None
        return self.app.hub.pairing.check(cookie.value if cookie else None)

    def host_ok(self):
        # An unexpected name here means DNS rebinding: some website pointing at this address.
        return (self.headers.get("Host") or "").lower() in self.app.hosts

    # -- routes -------------------------------------------------------------
    def do_GET(self):
        path = self.path.partition("?")[0]
        if not self.host_ok():
            return self.reply(421, {"error": "wrong host"})
        if path in STATIC:
            name, kind = STATIC[path]
            return self.reply(200, (paths.WEB / name).read_bytes(), kind)
        if path == "/islet.crt" and self.app.ca:
            return self.reply(200, self.app.ca.read_bytes(), "application/x-x509-ca-cert",
                              [("Content-Disposition", 'attachment; filename="islet.crt"')])
        device = self.device()
        if path == "/api/events":
            return self.events(device) if device else self.reply(401, {"error": "not paired"})
        if path == "/api/me":
            return self.reply(200, {"paired": bool(device), "secure": self.app.secure})
        if path == "/api/art" and device:
            art = self.app.hub.media.art()
            return self.reply(200, art[1], art[0]) if art else self.reply(404)
        return self.reply(404 if device else 401, {"error": "not found" if device else "not paired"})

    def do_POST(self):
        # One request per connection. The body is read before anything is refused: closing with
        # some of it unread makes Windows drop the connection, and the refusal with it.
        self.close_connection = True
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = 0
        raw = self.rfile.read(size) if 0 < size <= MAX_BODY else b""
        scheme = "https" if self.app.secure else "http"
        if not self.host_ok() or self.headers.get("Origin") not in {f"{scheme}://{h}" for h in self.app.hosts}:
            return self.reply(403, {"error": "wrong origin"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "expected JSON"})
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.reply(400, {"error": "bad request"})
        hub = self.app.hub
        if self.path == "/api/pair":
            token = hub.pairing.redeem(body.get("code", ""), body.get("name") or "iPhone")
            if not token:
                time.sleep(0.5)
                return self.reply(403, {"error": "That code is wrong or has expired. Get a new one on the island."})
            for fn in list(hub.phone_listeners):
                fn()
            flags = "; Secure" if self.app.secure else ""
            return self.reply(200, {"ok": True}, headers=[
                ("Set-Cookie", f"islet={token}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict{flags}")])
        device = self.device()
        if not device:
            return self.reply(401, {"error": "not paired"})
        if self.path == "/api/decide":
            ok = hub.decide(str(body.get("id")), body.get("decision"), f"phone: {device['name']}", body.get("answers"))
            return self.reply(200, {"ok": True}) if ok else self.reply(409, {"error": "This request was already answered."})
        if self.path == "/api/media":
            hub.media.control(body.get("action"))
            hub.kick.set()
            return self.reply(200, {"ok": True})
        return self.reply(404, {"error": "not found"})

    def events(self, device):
        """Server-sent events: `agents` and `status`, each a full snapshot."""
        app, hub = self.app, self.app.hub
        self.close_connection = True
        self.send_response(200)
        for k, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("Connection", "close")):
            self.send_header(k, v)
        self.end_headers()
        sent = {"agents": -1, "status": -1}
        hub.watch(1)
        try:
            while app.open and hub.pairing.check_id(device["id"]):
                with app.cond:
                    if sent == app.version:
                        app.cond.wait(10)
                    version = dict(app.version)
                out = b": ping\n\n"
                for kind, read in (("agents", hub.agents), ("status", lambda: hub.status)):
                    if sent[kind] != version[kind]:
                        out += f"event: {kind}\ndata: {json.dumps(read())}\n\n".encode()
                sent = version
                self.wfile.write(out)
                self.wfile.flush()
        finally:
            hub.watch(-1)
