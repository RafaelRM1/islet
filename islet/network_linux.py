"""The parts of network.py that ask NetworkManager, Avahi and ufw."""
import socket
import subprocess

FIREWALL_HINT = "Your firewall (ufw) is on. If the phone cannot connect, run this once in a terminal:"


def network_id(iface):
    """NetworkManager's id for the network in use, so "home Wi-Fi" never means "any Wi-Fi"."""
    try:
        r = subprocess.run(["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", iface], capture_output=True, text=True, timeout=4)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def local_name():
    """This computer's .local name when Avahi is announcing it. It survives IP changes."""
    try:
        up = subprocess.run(["systemctl", "is-active", "--quiet", "avahi-daemon"], timeout=4).returncode == 0
    except (OSError, subprocess.SubprocessError):
        up = False
    return f"{socket.gethostname().split('.')[0].lower()}.local" if up else None


def firewall_command(c, port):
    """The ufw rule the phone needs, if ufw is on. Reading its rules needs root, so this may already be set."""
    try:
        with open("/etc/ufw/ufw.conf") as f:
            if not any(line.strip().lower() == "enabled=yes" for line in f):
                return None
    except OSError:
        return None
    if c["mode"] == "tunnel":
        return f"sudo ufw allow in on {c['iface']} to any port {port} proto tcp"
    return f"sudo ufw allow from {c['subnet']} to any port {port} proto tcp"
