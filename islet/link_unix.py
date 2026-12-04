"""How hooks reach Islet on Linux: a Unix socket only this user can open."""
import os
import select
import socket
import struct

from . import paths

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


def connect():
    s = socket.socket(socket.AF_UNIX)
    try:
        s.connect(str(paths.socket_path()))
    except BaseException:
        s.close()
        raise
    return s


def peer(conn):
    """Process id on the other end, or None if it belongs to another user."""
    pid, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return pid if uid == os.getuid() else None


def hung_up(conn):
    return bool(select.select([conn], [], [], 0)[0] and not conn.recv(64))


class Listener:
    def __init__(self):
        self.path = paths.socket_path()
        paths.private_dir(self.path.parent)
        if self.path.exists():
            try:
                connect().close()
                raise SystemExit("Islet is already running.")
            except (ConnectionRefusedError, FileNotFoundError):
                self.path.unlink(missing_ok=True)
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self.sock.listen(64)

    def accept(self):
        return self.sock.accept()[0]

    def close(self):
        self.sock.close()
        self.path.unlink(missing_ok=True)
