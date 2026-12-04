"""How hooks reach Islet on Windows: a named pipe only this user can open.

The pipe gets a new random name at every start, written to a file in your profile. Pipe names
are shared by everyone on the computer, so with a fixed one another user could take it first
and answer your agents.
"""
import _winapi
import ctypes
import os
import secrets
from ctypes import wintypes as w

import psutil

from . import paths

# Keep in step with hooks/islet-hook.cs and hooks/opencode-islet.js.
NAME_FILE = paths.BASE / "pipe"
SHELLS = {"sh", "bash", "dash", "zsh", "fish", "env", "timeout", "cmd", "powershell", "pwsh", "conhost"}
REJECT_REMOTE = 0x8
IDENTIFY_ONLY = 0x110000  # the other end may learn who we are, but not act as us
WAITED_TOO_LONG, BUSY, NO_DATA, IO_PENDING = 121, 231, 232, 997

_k = ctypes.WinDLL("kernel32", use_last_error=True)
_a = ctypes.WinDLL("advapi32", use_last_error=True)
_k.LocalFree.argtypes = [w.LPVOID]
_k.GetCurrentProcess.restype = _k.CreateEventW.restype = w.HANDLE
_k.CreateEventW.argtypes = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR]
_k.SetEvent.argtypes = [w.HANDLE]
_k.CloseHandle.argtypes = [w.HANDLE]
_k.GetNamedPipeClientProcessId.argtypes = [w.HANDLE, ctypes.POINTER(w.ULONG)]
_a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
_a.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD)]
_a.ConvertSidToStringSidW.argtypes = [w.LPVOID, ctypes.POINTER(w.LPWSTR)]
_a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(w.LPVOID), w.LPVOID]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", w.DWORD), ("descriptor", w.LPVOID), ("inherit", w.BOOL)]


def _check(ok):
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


def _user_sid():
    token = w.HANDLE()
    _check(_a.OpenProcessToken(_k.GetCurrentProcess(), 0x8, ctypes.byref(token)))  # TOKEN_QUERY
    try:
        size = w.DWORD()
        _a.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        _check(_a.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)))
        text = w.LPWSTR()
        _check(_a.ConvertSidToStringSidW(ctypes.cast(buf, ctypes.POINTER(w.LPVOID))[0], ctypes.byref(text)))
        try:
            return text.value
        finally:
            _k.LocalFree(ctypes.cast(text, w.LPVOID))
    finally:
        _k.CloseHandle(token)


def _only_this_user():
    """Security attributes that let this user in and nobody else. Lives as long as Islet does."""
    descriptor = w.LPVOID()
    _check(_a.ConvertStringSecurityDescriptorToSecurityDescriptorW(f"D:P(A;;GA;;;{_user_sid()})", 1, ctypes.byref(descriptor), None))
    return _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)


class Conn:
    """The few socket methods Islet needs, on top of a pipe handle."""

    def __init__(self, handle):
        self.handle = handle
        self.timeout = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def settimeout(self, seconds):
        self.timeout = seconds

    def _finish(self, ov, err):
        if err == IO_PENDING:
            ms = _winapi.INFINITE if self.timeout is None else int(self.timeout * 1000)
            if _winapi.WaitForSingleObject(ov.event, ms) != _winapi.WAIT_OBJECT_0:
                ov.cancel()
                ov.GetOverlappedResult(True)  # the buffer must outlive the cancelled operation
                raise TimeoutError("timed out")
        return ov.GetOverlappedResult(True)[0]

    def recv(self, size):
        try:
            ov, err = _winapi.ReadFile(self.handle, size, overlapped=True)
            n = self._finish(ov, err)
        except BrokenPipeError:
            return b""
        return bytes(ov.getbuffer()[:n])

    def sendall(self, data):
        view = memoryview(data)
        while view:
            ov, err = _winapi.WriteFile(self.handle, view[:65536], overlapped=True)
            view = view[self._finish(ov, err):]

    def close(self):
        if self.handle is not None:
            _winapi.CloseHandle(self.handle)
            self.handle = None


def _current_name():
    if given := os.environ.get("ISLET_SOCKET"):
        return given
    return NAME_FILE.read_text(encoding="ascii").strip()


def connect():
    name = _current_name()
    while True:
        try:
            return Conn(_winapi.CreateFile(name, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, _winapi.NULL, _winapi.OPEN_EXISTING,
                                           _winapi.FILE_FLAG_OVERLAPPED | IDENTIFY_ONLY, _winapi.NULL))
        except OSError as e:
            if e.winerror != BUSY:
                raise
        _winapi.WaitNamedPipe(name, 1000)


def peer(conn):
    pid = w.ULONG()
    # Whose process it is was already decided by the pipe's access list.
    return pid.value if _k.GetNamedPipeClientProcessId(conn.handle, ctypes.byref(pid)) else None


def hung_up(conn):
    try:
        if _winapi.PeekNamedPipe(conn.handle)[0]:
            conn.recv(64)
        return False
    except OSError:
        return True


class Listener:
    def __init__(self):
        try:
            connect().close()
            running = True
        except OSError as e:
            running = e.winerror in (BUSY, WAITED_TOO_LONG)  # there, but with its hands full
        if running:
            raise SystemExit("Islet is already running.")
        self.name = os.environ.get("ISLET_SOCKET")
        self.owns_file = not self.name
        if self.owns_file:
            self.name = rf"\\.\pipe\islet-{secrets.token_hex(16)}"
        self.security = _only_this_user()
        self.closing = _k.CreateEventW(None, True, False, None)
        self.next = self._instance(_winapi.FILE_FLAG_FIRST_PIPE_INSTANCE)
        if self.owns_file:
            paths.write_private(NAME_FILE, self.name)

    def _instance(self, flags=0):
        return _winapi.CreateNamedPipe(
            self.name, _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED | flags, REJECT_REMOTE,  # byte mode, blocking
            _winapi.PIPE_UNLIMITED_INSTANCES, 65536, 65536, 0, ctypes.addressof(self.security))

    def accept(self):
        while True:
            handle = self.next
            try:
                ov = _winapi.ConnectNamedPipe(handle, overlapped=True)
                which = _winapi.WaitForMultipleObjects([ov.event, self.closing], False, _winapi.INFINITE)
                if which != _winapi.WAIT_OBJECT_0:
                    ov.cancel()
                    ov.GetOverlappedResult(True)
                    _winapi.CloseHandle(handle)
                    raise ConnectionAbortedError("closed")
                _, err = ov.GetOverlappedResult(True)
            except OSError as e:
                if isinstance(e, ConnectionAbortedError):
                    raise
                if e.winerror != NO_DATA:
                    raise
                err = NO_DATA  # came and went before we looked
            # There is always an instance waiting, so a hook never finds the pipe missing.
            self.next = self._instance()
            if err != NO_DATA:
                return Conn(handle)
            _winapi.CloseHandle(handle)

    def close(self):
        _k.SetEvent(self.closing)
        if self.owns_file:
            NAME_FILE.unlink(missing_ok=True)



def agent_process(pid, is_agent):
    """Identify the agent behind a hook: the first ancestor that is not a shell."""
    try:
        p = psutil.Process(pid)
        if not is_agent:
            p = p.parent()  # None if it is gone, even when its number was reused
        for _ in range(6):
            if p is None:
                return None
            if p.name().lower().removesuffix(".exe") not in SHELLS:
                return p.pid, p.create_time()
            p = p.parent()
    except psutil.Error:
        pass
    return None


def alive(proc):
    try:
        return psutil.Process(proc[0]).create_time() == proc[1]
    except psutil.AccessDenied:
        return True
    except psutil.Error:
        return False
