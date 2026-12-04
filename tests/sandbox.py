"""A throwaway home for the tests, so they never touch your own Islet or agents."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = sys.platform == "win32"
sys.path.insert(0, str(ROOT))


def create(prefix):
    tmp = Path(tempfile.mkdtemp(prefix=prefix, dir=None if WINDOWS else f"/run/user/{os.getuid()}"))
    os.environ.update(ISLET_SOCKET=rf"\\.\pipe\{tmp.name}" if WINDOWS else str(tmp / "s"), XDG_CONFIG_HOME=str(tmp / "cfg"),
                      XDG_STATE_HOME=str(tmp / "state"), XDG_DATA_HOME=str(tmp / "data"))
    if WINDOWS:
        os.environ["LOCALAPPDATA"] = str(tmp / "local")
    return tmp


# On Windows, first: powershell -File packaging\\windows\\build.ps1 -HookOnly
HOOK = ROOT / ("build/islet-hook.exe" if WINDOWS else "islet/hooks/islet-hook.py")
