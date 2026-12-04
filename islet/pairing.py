"""Phones allowed to connect. Codes are short-lived and single-use; tokens are stored hashed."""
import hashlib
import hmac
import json
import secrets
import threading
import time

from . import paths

ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"  # no look-alikes
CODE_LIFE, MAX_TRIES = 300, 5


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Pairing:
    def __init__(self, path=None):
        self.path = path or paths.CONFIG / "devices.json"
        self.lock = threading.Lock()
        self.devices = paths.read_json(self.path, [])
        self.code = None
        self.expires = self.tries = 0

    def _save(self):
        paths.private_dir(self.path.parent)
        paths.write_private(self.path, json.dumps(self.devices, indent=2))

    def new_code(self):
        with self.lock:
            self.code = "".join(secrets.choice(ALPHABET) for _ in range(8))
            self.expires, self.tries = time.time() + CODE_LIFE, MAX_TRIES
            return self.code, self.expires

    def cancel(self):
        with self.lock:
            self.code = None

    def redeem(self, code, name):
        """Exchange a valid code for a device token, or return None."""
        code = "".join(c for c in str(code).upper() if c.isalnum())
        with self.lock:
            if not self.code or time.time() > self.expires:
                self.code = None
                return None
            if not hmac.compare_digest(code.encode(), self.code.encode()):
                self.tries -= 1
                if self.tries <= 0:
                    self.code = None
                return None
            self.code = None
            token = secrets.token_urlsafe(32)
            self.devices.append({"id": secrets.token_hex(4), "name": str(name)[:40] or "Phone", "hash": _hash(token), "paired": time.time()})
            self._save()
            return token

    def check(self, token):
        if not token:
            return None
        h = _hash(token)
        with self.lock:
            return next((d for d in self.devices if hmac.compare_digest(d["hash"], h)), None)

    def check_id(self, device_id):
        with self.lock:
            return any(d["id"] == device_id for d in self.devices)

    def revoke(self, device_id):
        with self.lock:
            self.devices = [d for d in self.devices if d["id"] != device_id]
            self._save()

    def public(self):
        with self.lock:
            return [{"id": d["id"], "name": d["name"], "paired": d["paired"]} for d in self.devices]
