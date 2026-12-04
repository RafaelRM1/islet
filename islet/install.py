"""Install for the current user and connect the agents, reversibly.

Agent config files are merged, not replaced: every other setting and hook stays, and a
copy of the original is kept next to it before the first change.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import link, network, paths

APP = paths.DATA / "app"
HOOK = APP / "islet" / "hooks" / "islet-hook.py"
PLUGIN_SOURCE = paths.PKG / "hooks" / "opencode-islet.js"
BIN = paths.HOME / ".local" / "bin" / "islet"
APPLICATIONS = Path(os.environ.get("XDG_DATA_HOME") or paths.HOME / ".local/share") / "applications" / "islet.desktop"
AUTOSTART = paths.XDG_CONFIG / "autostart" / "islet.desktop"
if paths.WINDOWS:
    from . import windows
    # Setup puts the program here; from a source folder, packaging/windows/build.ps1 makes the hook.
    PACKAGED = getattr(sys, "frozen", False)
    APP = Path(sys.executable).parent if PACKAGED else paths.PKG.parent / "build"
    HOOK = APP / "islet-hook.exe"

CLAUDE = Path(os.environ.get("CLAUDE_CONFIG_DIR") or paths.HOME / ".claude") / "settings.json"
CODEX = Path(os.environ.get("CODEX_HOME") or paths.HOME / ".codex") / "hooks.json"
OPENCODE = paths.XDG_CONFIG / "opencode" / "plugins" / "islet.js"

WAIT = 6 * 3600 + 60  # a little longer than Islet holds a request, so Islet lets go first
EVENTS = {
    "claude": ["SessionStart", "UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse", "PostToolUseFailure",
               "Notification", "Stop", "StopFailure", "SessionEnd"],
    "codex": ["SessionStart", "UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse", "PostModelRequest",
              "Stop", "Interrupt", "SessionEnd"],
}
PACKAGES = {"gi": "python3-gi", "cairo": "python3-gi-cairo", "psutil": "python3-psutil", "qrcode": "python3-qrcode", "cryptography": "python3-cryptography"}
if paths.WINDOWS:
    PACKAGES = {"clr": "pythonnet", "webview": "pywebview", "psutil": "psutil", "qrcode": "qrcode", "cryptography": "cryptography", "winrt": "winrt-runtime"}


def hook_command(agent, *more):
    if paths.WINDOWS:
        if agent == "claude":  # started directly, whatever shell it would use
            return {"command": str(HOOK), "args": [agent, *more]}
        command = f"{windows.command_path(HOOK)} {agent}"
        return {"command": command, "commandWindows": command}
    words = " ".join((agent, *more))
    return {"command": f"'{HOOK}' {words}" if " " in str(HOOK) else f"{HOOK} {words}"}


def ours(handler):
    command = str(handler.get("command", "")) if isinstance(handler, dict) else ""
    return "islet-hook.py" in command or "islet-hook.exe" in command.lower()


def without_hooks(config):
    """`config` with Islet's handlers removed and nothing else touched."""
    config = json.loads(json.dumps(config))
    hooks = config.get("hooks")
    if not isinstance(hooks, dict):
        return config
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            kept = [h for h in group.get("hooks", []) if not ours(h)]
            if kept or not group.get("hooks"):
                groups.append({**group, "hooks": kept} if "hooks" in group else group)
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if not hooks:
        del config["hooks"]
    return config


def with_hooks(config, agent):
    config = without_hooks(config)
    hooks = config.setdefault("hooks", {})
    for event in EVENTS[agent]:
        timeout = WAIT if event == "PermissionRequest" else 3
        hooks.setdefault(event, []).append({"hooks": [{"type": "command", **hook_command(agent), "timeout": timeout}]})
    if agent == "claude":
        # Waits in the background for a message typed in Islet, which wakes the idle session.
        hooks["Stop"].append({"hooks": [{"type": "command", **hook_command(agent, "reply"), "asyncRewake": True, "timeout": WAIT}]})
    return config


def edit_json(path, change, keep_copy=True):
    """Apply `change` to a JSON file, through symlinks, keeping its mode and one backup."""
    path = Path(os.path.realpath(path))
    exists = path.exists()
    text = path.read_text(encoding="utf-8-sig") if exists else ""  # Windows editors may add a byte order mark
    if text.strip():
        try:
            before = json.loads(text)
        except ValueError as e:
            raise SystemExit(f"{path} is not valid JSON ({e}). Nothing was changed; fix it and run this again.")
        if not isinstance(before, dict):
            raise SystemExit(f"{path} does not contain a JSON object. Nothing was changed.")
    else:
        before = {}
    after = change(before)
    if after == before:
        return False
    mode = 0o600
    if exists:
        mode = path.stat().st_mode & 0o777
        backup = path.with_name(f"{path.name}.before-islet")
        if keep_copy and not backup.exists():
            shutil.copy2(path, backup)
    paths.write_private(path, json.dumps(after, indent=2, ensure_ascii=False) + "\n", mode)
    return True


def desktop_entry():
    return ("[Desktop Entry]\nType=Application\nName=Islet\nComment=Keep an eye on your coding agents\n"
            f"Exec={BIN}\nIcon={APP / 'islet/web/icon.png'}\nCategories=Development;Utility;\nTerminal=false\nX-GNOME-Autostart-enabled=true\n")


def missing():
    if getattr(sys, "frozen", False):
        return []  # Setup brings everything
    import importlib
    out = []
    for module, package in PACKAGES.items():
        try:
            importlib.import_module(module)
        except ImportError:
            out.append(package)
    if paths.WINDOWS:
        return out
    try:
        import gi
        gi.require_version("WebKit2", "4.1")
    except (ImportError, ValueError):
        out.append("gir1.2-webkit2-4.1")
    return out


def connect_agents(targets):
    if "claude" in targets:
        edit_json(CLAUDE, lambda c: with_hooks(c, "claude"))
    if "codex" in targets:
        edit_json(CODEX, lambda c: with_hooks(c, "codex"))
    if "opencode" in targets:
        paths.write_private(OPENCODE, PLUGIN_SOURCE.read_text(encoding="utf-8"), 0o644)


def install(args):
    if paths.WINDOWS and not PACKAGED:
        print("On Windows, Islet is installed with IsletSetup.exe. See packaging/windows.")
        return 1
    if missing():
        print(f"Some packages are missing. Install them, then run this again:\n\n  sudo apt install {' '.join(missing())}")
        return 1
    targets = [] if args.no_agents else args.only or ["claude", "codex", "opencode"]
    print("This will:")
    if paths.WINDOWS:
        print(f"  add to your PATH     {APP}")
    else:
        print(f"  copy the app to      {APP}")
        print(f"  add the command      {BIN}")
        print(f"  add a menu entry     {APPLICATIONS}")
    if not args.no_autostart:
        print(f"  start at login       {'yes' if paths.WINDOWS else AUTOSTART}")
    if "claude" in targets:
        print(f"  add hooks to         {CLAUDE}")
    if "codex" in targets:
        print(f"  add hooks to         {CODEX}")
    if "opencode" in targets:
        print(f"  add a plugin         {OPENCODE}")
    print("Your other settings and hooks stay as they are. Phone access stays off until you turn it on.")
    if not args.yes and input("\nContinue? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Nothing was changed.")
        return 1

    if paths.WINDOWS:
        windows.user_path(APP, True)
        windows.autostart(None if args.no_autostart else APP / "isletw.exe")
    else:
        copy_app(args)
    connect_agents(targets)

    print("\nInstalled. Start it from the menu (Islet) or with:\n\n  islet\n")
    if "codex" in targets:
        print("Codex needs one more step: it only runs hooks you have trusted.\nOpen Codex, type /hooks, and trust the Islet entries.\n")
    print("Agent sessions that are already open may need a restart to pick this up.")
    if not paths.WINDOWS and str(BIN.parent) not in os.environ.get("PATH", "").split(":"):
        print(f"{BIN.parent} is not on your PATH in this terminal; opening a new one usually fixes that.")
    return 0


def copy_app(args):
    source = paths.PKG.resolve()
    if source != (APP / "islet").resolve():
        fresh = APP.with_name(f"app.new.{os.getpid()}")
        shutil.copytree(source, fresh / "islet", ignore=shutil.ignore_patterns("__pycache__"))
        if APP.exists():
            old = APP.with_name(f"app.old.{os.getpid()}")
            APP.rename(old)
            fresh.rename(APP)
            shutil.rmtree(old)
        else:
            fresh.rename(APP)
    HOOK.chmod(0o755)
    launcher = f"#!/bin/sh\nPYTHONPATH='{APP}' exec /usr/bin/python3 -m islet \"$@\"\n"
    paths.write_private(BIN, launcher, 0o755)
    paths.write_private(APPLICATIONS, desktop_entry(), 0o644)
    if not args.no_autostart:
        paths.write_private(AUTOSTART, desktop_entry(), 0o644)


def remove_data():
    """The web view's processes hold its files for a moment after the island closes."""
    for _ in range(40):
        shutil.rmtree(paths.BASE, ignore_errors=True)
        if not paths.BASE.exists():
            return
        time.sleep(0.5)
    print(f"Some files are still in use. You can delete this folder yourself: {paths.BASE}")


def uninstall(args):
    print("This disconnects the agents and removes the app, its settings and paired phones.")
    if not args.yes and input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
        return 1
    if paths.WINDOWS:
        windows.quit_running()
    for path in (CLAUDE, CODEX):
        if path.exists():
            edit_json(path, without_hooks, keep_copy=False)
    if CODEX.exists() and json.loads(CODEX.read_text(encoding="utf-8-sig") or "{}") == {} and not CODEX.with_name("hooks.json.before-islet").exists():
        CODEX.unlink()
    OPENCODE.unlink(missing_ok=True)
    if paths.WINDOWS:
        windows.autostart(None)
        windows.user_path(APP, False)
        remove_data()
        print("Disconnected. The program itself is removed under Settings, Apps, Installed apps.")
        return 0
    for path in (AUTOSTART, APPLICATIONS, BIN):
        path.unlink(missing_ok=True)
    for folder in (paths.DATA, paths.CONFIG, paths.STATE):
        shutil.rmtree(folder, ignore_errors=True)
    print("Removed. If Islet is still running, close it with Quit Islet.")
    return 0


def connected(path):
    try:
        return any(ours(h) for groups in json.loads(path.read_text(encoding="utf-8-sig")).get("hooks", {}).values() for g in groups for h in g.get("hooks", []))
    except (OSError, ValueError, AttributeError):
        return False


def version(command):
    program = shutil.which(command)
    if not program:
        return "not installed"
    try:
        out = subprocess.run([program, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10).stdout.strip()
        return out.splitlines()[0] if out else "installed"
    except (OSError, subprocess.SubprocessError):
        return "installed, but --version failed"


def doctor(_args):
    try:
        link.connect().close()
        running = "yes"
    except OSError:
        running = "no"
    print(f"Packages missing   {' '.join(missing()) or 'none'}")
    print(f"Islet running      {running}")
    print(f"Claude Code        {version('claude')}; hooks {'connected' if connected(CLAUDE) else 'not connected'}")
    print(f"Codex              {version('codex')}; hooks {'connected (trust them once with /hooks in Codex)' if connected(CODEX) else 'not connected'}")
    print(f"OpenCode           {version('opencode')}; plugin {'connected' if OPENCODE.exists() else 'not connected'}")
    if OPENCODE.exists() and OPENCODE.read_text(encoding="utf-8") != PLUGIN_SOURCE.read_text(encoding="utf-8"):
        print("                   the plugin is from another Islet version; run: islet install")
    phone = paths.read_json(paths.CONFIG / "config.json", {}).get("phone", {"mode": "off"})
    print(f"Phone access       {phone['mode']}")
    where, reason = network.desired(phone) if phone["mode"] != "off" else (None, None)
    if reason:
        print(f"                   {reason}")
    if where and (rule := network.firewall_command(where, phone["port"])):
        print(f"                   {network.FIREWALL_HINT}\n                   {rule}")
    return 0
