import argparse
import sys

from . import paths


def main():
    parser = argparse.ArgumentParser(prog="islet", description="An island for your coding agents.")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="start the island (default)")
    p = sub.add_parser("install", help="install for your user and connect the agents")
    p.add_argument("--yes", action="store_true", help="do not ask before changing files")
    p.add_argument("--only", choices=["claude", "codex", "opencode"], action="append", help="connect only this agent (repeatable)")
    p.add_argument("--no-autostart", action="store_true", help="do not start with your session")
    p.add_argument("--no-agents", action="store_true", help="do not connect any agent")
    p = sub.add_parser("uninstall", help="disconnect the agents and remove the app")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("doctor", help="check what is installed and connected")
    sub.add_parser("demo", help="send sample sessions to the running island")
    p = sub.add_parser("wireguard", help="create a private tunnel for your iPhone, no account needed")
    p.add_argument("--endpoint", help="address the phone dials, if not this computer's LAN address (host or host:port)")
    if paths.WINDOWS:
        sub.add_parser("quit", help="close the running island")
        for stream in (sys.stdout, sys.stderr):
            if stream:  # the windowed program has none; the console may not speak UTF-8
                stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser.parse_args()

    if args.cmd in (None, "run"):
        if paths.WINDOWS:
            from . import island_windows as island
        else:
            from . import island
        from .hub import Hub
        hub = Hub()
        hub.start()
        try:
            island.run(hub)
        finally:
            hub.stop()
    elif args.cmd == "quit":
        from . import windows
        sys.exit(0 if windows.quit_running() else "Islet did not close.")
    elif args.cmd == "demo":
        from . import demo
        demo.run()
    elif args.cmd == "wireguard":
        from . import wireguard
        wireguard.run(args.endpoint)
    else:
        from . import install
        sys.exit(getattr(install, args.cmd)(args))


main()
