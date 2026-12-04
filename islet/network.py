"""Which private addresses this computer has, and how safe each one is to serve on."""
import ipaddress
import re
import socket
import subprocess

import psutil

PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]
# Your own tunnels only. A commercial VPN (wg-mullvad, nordlynx...) is not a private network.
TUNNEL = re.compile(r"(islet|wg\d+|tailscale\d+)$")
IGNORED = ("lo", "docker", "br-", "veth", "virbr", "vmnet", "vbox", "lxc", "podman")


def is_private(ip):
    return any(ipaddress.ip_address(ip) in n for n in PRIVATE)


def network_id(iface):
    """NetworkManager's id for the network in use, so "home Wi-Fi" never means "any Wi-Fi"."""
    try:
        r = subprocess.run(["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", iface], capture_output=True, text=True, timeout=4)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def candidates():
    """[{iface, ip, subnet, mode}] with encrypted tunnels first."""
    found, stats = [], psutil.net_if_stats()
    for iface, addrs in psutil.net_if_addrs().items():
        if iface.startswith(IGNORED) or not (stats.get(iface) and stats[iface].isup):
            continue
        for a in addrs:
            if a.family == socket.AF_INET and is_private(a.address):
                net = ipaddress.ip_network(f"{a.address}/{a.netmask or 32}", strict=False)
                found.append({"iface": iface, "ip": a.address, "subnet": str(net),
                              "mode": "tunnel" if TUNNEL.match(iface) else "lan"})
    return sorted(found, key=lambda c: (c["mode"] != "tunnel", c["iface"]))


def desired(phone, found=None):
    """The candidate the saved settings point at right now, or (None, reason)."""
    if phone["mode"] == "off":
        return None, None
    found = candidates() if found is None else found
    match = next((c for c in found if c["iface"] == phone["iface"] and c["mode"] == phone["mode"]), None)
    if not match:
        return None, f"{phone['iface']} is not connected"
    if match["mode"] == "lan" and network_id(match["iface"]) != phone["network"]:
        return None, "Paused: this is a different network from the one you allowed"
    return match, None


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
