import json
import os
import sys
import tempfile
from pathlib import Path

WINDOWS = sys.platform == "win32"
HOME = Path.home()
PKG = Path(__file__).resolve().parent
WEB = PKG / "web"


def _xdg(var, default):
    value = os.environ.get(var)
    return Path(value) if value and os.path.isabs(value) else default


XDG_CONFIG = _xdg("XDG_CONFIG_HOME", HOME / ".config")  # OpenCode keeps to this on Windows too
if WINDOWS:
    # Inside your profile, which other users cannot open.
    BASE = _xdg("LOCALAPPDATA", HOME / "AppData/Local") / "Islet"
    CONFIG, STATE, DATA = BASE / "config", BASE / "state", BASE / "data"
else:
    CONFIG = XDG_CONFIG / "islet"
    STATE = _xdg("XDG_STATE_HOME", HOME / ".local/state") / "islet"
    DATA = _xdg("XDG_DATA_HOME", HOME / ".local/share") / "islet"


def socket_path():
    # Keep in step with hooks/islet-hook.py and hooks/opencode-islet.js. Agents may
    # scrub the environment, so this does not depend on XDG_RUNTIME_DIR.
    return Path(os.environ.get("ISLET_SOCKET") or f"/run/user/{os.getuid()}/islet/islet.sock")


def private_dir(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def write_private(path, data, mode=0o600):
    """Atomically replace `path`; readers never see a half-written file."""
    if isinstance(data, str):
        data = data.encode()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        if not WINDOWS:  # there, the folder's access list decides
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except ValueError:
        # Keep the broken file for the user instead of overwriting it on next save.
        os.replace(path, f"{path}.broken")
        return default
