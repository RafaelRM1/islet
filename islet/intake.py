"""Unix socket the agents' hooks talk to.

It accepts events and holds permission requests open. It deliberately has no way to
*answer* a request: only the island and paired phones can do that.
"""
import json
import os
import select
import socket
import struct
import threading
import time

from . import adapters, paths

MAX_PAYLOAD = 32 * 1024 * 1024
SHELLS = {"sh", "bash", "dash", "zsh", "fish", "env", "timeout"}


def _stat(pid):
    with open(f"/proc/{pid}/stat") as f:
        raw = f.read()
    comm = raw[raw.index("(") + 1:raw.rindex(")")]
    rest = raw[raw.rindex(")") + 2:].split()
    return comm, int(rest[1]), int(rest[19])  # name, parent, start time


def agent_process(pid, is_agent):
    """Identify the agent behind a hook: the first ancestor that is not a shell."""
    try:
        if not is_agent:
            pid = _stat(pid)[1]
        for _ in range(6):
            comm, parent, start = _stat(pid)
            if comm not in SHELLS:
                return (pid, start) if pid > 1 else None
            pid = parent
    except (OSError, ValueError, IndexError):
        pass
    return None


def alive(proc):
    try:
        return _stat(proc[0])[2] == proc[1]
    except (OSError, ValueError, IndexError):
        return False


class Intake:
    def __init__(self, store, config):
        self.store, self.config = store, config
        self.path = paths.socket_path()
        self.sock = None

    def start(self):
        paths.private_dir(self.path.parent)
        if self.path.exists():
            probe = socket.socket(socket.AF_UNIX)
            try:
                probe.connect(str(self.path))
                raise SystemExit("Islet is already running.")
            except (ConnectionRefusedError, FileNotFoundError):
                self.path.unlink(missing_ok=True)
            finally:
                probe.close()
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self.sock.listen(64)
        threading.Thread(target=self._accept, daemon=True, name="intake").start()

    def stop(self):
        if self.sock:
            self.sock.close()
            self.path.unlink(missing_ok=True)

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            try:
                pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.getuid():
                    return
                conn.settimeout(5)
                head, payload = self._read(conn)
                agent = head.get("agent")
                ask = adapters.handle(self.store, agent, payload, agent_process(pid, agent == "opencode"))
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
                if select.select([conn], [], [], 0)[0] and not conn.recv(64):
                    return  # the agent closed the hook: answered over there
                if time.time() > r.expires:
                    self.store.decide(r.id, "terminal")
            answer = ask.encode(r.decision)
            if answer:
                conn.sendall(answer)
        finally:
            self.store.leave_request(r)
