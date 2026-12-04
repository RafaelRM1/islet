import argparse
import signal
import sys


def main():
    parser = argparse.ArgumentParser(prog="islet", description="An island for your coding agents.")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="start the island (default)")
    p = sub.add_parser("install", help="install for your user and connect the agents")
    p.add_argument("--yes", action="store_true", help="do not ask before changing files")
    p.add_argument("--only", choices=["claude", "codex", "opencode"], action="append", help="connect only this agent (repeatable)")
    p.add_argument("--no-autostart", action="store_true", help="do not start with your session")
    p = sub.add_parser("uninstall", help="disconnect the agents and remove the app")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("doctor", help="check what is installed and connected")
    sub.add_parser("demo", help="send sample sessions to the running island")
    p = sub.add_parser("wireguard", help="create a private tunnel for your iPhone, no account needed")
    p.add_argument("--endpoint", help="address the phone dials, if not this computer's LAN address (host or host:port)")
    args = parser.parse_args()

    if args.cmd in (None, "run"):
        from . import island
        from .hub import Hub
        from gi.repository import GLib, Gtk
        hub = Hub()
        hub.start()
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda *_: Gtk.main_quit())
        try:
            island.run(hub)
        finally:
            hub.stop()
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
