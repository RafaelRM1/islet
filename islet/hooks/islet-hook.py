#!/usr/bin/python3 -IS
# Hook for Claude Code and Codex. Runs on every tool call, so it imports next to nothing.
# Whatever goes wrong here, it exits 0 and prints nothing: the agent then behaves
# exactly as if Islet was not installed. It never allows anything by itself.
import os
import socket
import sys


def main():
    agent = sys.argv[1]
    body = sys.stdin.buffer.read()
    wait = b'"PermissionRequest"' in body
    path = os.environ.get("ISLET_SOCKET") or "/run/user/%d/islet/islet.sock" % os.getuid()
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(1)
    s.connect(path)
    head = '{"agent":"%s","wait":%s,"size":%d}\n' % (agent, "true" if wait else "false", len(body))
    s.sendall(head.encode() + body)
    # Events: wait for the hang-up, so they are recorded in order. Requests: wait for a decision.
    s.settimeout(None if wait else 2)
    answer = b""
    while True:
        chunk = s.recv(65536)
        if not chunk:
            break
        answer += chunk
    if wait and answer:
        sys.stdout.buffer.write(answer)
        sys.stdout.buffer.flush()


try:
    main()
except Exception:
    pass
os._exit(0)
