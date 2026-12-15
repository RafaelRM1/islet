import copy
import json
import threading

from . import paths

DEFAULTS = {
    "weather": None,  # {"name", "lat", "lon", "unit"} once the user picks a city
    "phone": {"mode": "off", "iface": None, "network": None, "port": 8737},
    # How far below the top of the screen the island sits: just enough to clear browser tabs.
    "top": 34,
    "edge": True,  # stuck to the top edge of the screen, like a notch; off: "top" pixels below it
    "screen": None,  # which screen the island sits on (its id from the window code); the main one when unset or gone
    "messages": {"on": False},  # WhatsApp and Discord notifications on the island (Windows)
    "gemini": {"model": "gemini-3.8-flash"},  # used only once the user saves a key on the island
    # Servers, channels and calls through the Discord app's local RPC, with the user's own application (Windows)
    "discord": {"on": False, "client_id": None},
    # How long a permission request may wait for an answer here before it is handed
    # back to the agent's own prompt. Codex shows no prompt of its own meanwhile.
    "hold_seconds": {"claude": 21600, "codex": 1800, "opencode": 21600},
}


class Config:
    def __init__(self, path=None):
        self.path = path or paths.CONFIG / "config.json"
        self.lock = threading.Lock()
        saved = paths.read_json(self.path, {})
        self.data = copy.deepcopy(DEFAULTS)
        for key, value in saved.items():
            if isinstance(value, dict) and isinstance(self.data.get(key), dict):
                self.data[key].update(value)
            else:
                self.data[key] = value

    def get(self, key):
        with self.lock:
            return copy.deepcopy(self.data.get(key))

    def set(self, key, value):
        with self.lock:
            self.data[key] = value
            paths.private_dir(self.path.parent)
            paths.write_private(self.path, json.dumps(self.data, indent=2))
