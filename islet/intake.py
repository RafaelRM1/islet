"""What the agents' hooks talk to: a Unix socket, or a named pipe on Windows (see link.py).

It accepts events and holds permission requests open. It deliberately has no way to
*answer* a request: only the island and paired phones can do that.
"""
import json
import threading
import time

from . import adapters, link

MAX_PAYLOAD = 32 * 1024 * 1024


class Intake:
    def __init__(self, store, config):
        self.store, self.config = store, config
        self.listener = None

    def start(self):
        self.listener = link.Listener()
        threading.Thread(target=self._accept, daemon=True, name="intake").start()

    def stop(self):
        if self.listener:
            self.listener.close()

    def _accept(self):
        while True:
            try:
                conn = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            try:
                pid = link.peer(conn)
                if pid is None:
                    return
                conn.settimeout(5)
                head, payload = self._read(conn)
                agent = head.get("agent")
                ask = adapters.handle(self.store, agent, payload, link.agent_process(pid, agent == "opencode"))
                if ask and head.get("wait"):
                    self._hold(conn, agent, ask)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                # Hanging up means "no decision"; the agent carries on as if Islet was not there.
                return

    @staticmethod
    def _read(conn):
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk or len(buf) > 65536 * 2:
                raise ValueError("bad header")
            buf += chunk
        line, _, body = buf.partition(b"\n")
        head = json.loads(line)
        size = int(head["size"])
        if not 0 <= size <= MAX_PAYLOAD:
            raise ValueError("bad size")
        parts, got = [body], len(body)
        while got < size:
            chunk = conn.recv(min(1 << 20, size - got))
            if not chunk:
                raise ValueError("short body")
            parts.append(chunk)
            got += len(chunk)
        payload = json.loads(b"".join(parts)[:size])
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object")
        return head, payload

    def _hold(self, conn, agent, ask):
        hold = self.config.get("hold_seconds").get(agent, 1800)
        r = self.store.open_request(ask.session, ask.tool, ask.card, hold, ask.rid)
        try:
            while not r.done.wait(0.2):
                if link.hung_up(conn):
                    return  # the agent closed the hook: answered over there
                if time.time() > r.expires:
                    self.store.decide(r.id, "terminal")
            answer = ask.encode(r.decision)
            if answer:
                conn.sendall(answer)
        finally:
            self.store.leave_request(r)
