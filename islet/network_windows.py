"""The parts of network.py that ask Windows instead of NetworkManager, Avahi and ufw."""
import socket
import winreg

FIREWALL_HINT = "If the phone cannot connect, Windows Firewall is the usual reason. Run this once in PowerShell as administrator:"
RULE = "Islet phone"
ADAPTER = r"SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}\{%s}\Connection"
RULES = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
DNS = r"SYSTEM\CurrentControlSet\Services\Dnscache\Parameters"


def _value(key, name):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def network_id(iface):
    """Windows' id for the network in use, so "home Wi-Fi" never means "any Wi-Fi"."""
    from winrt.windows.networking.connectivity import NetworkConnectivityLevel, NetworkInformation
    try:
        for profile in NetworkInformation.get_connection_profiles():
            adapter = profile.network_adapter
            if adapter and profile.get_network_connectivity_level() != NetworkConnectivityLevel.NONE \
                    and _value(ADAPTER % str(adapter.network_adapter_id).upper(), "Name") == iface:
                return str(adapter.network_item.network_id)
    except OSError:
        pass
    return None


def local_name():
    """This computer's .local name, which Windows itself announces unless that was turned off."""
    if _value(DNS, "EnableMDNS") == 0:
        return None
    return f"{socket.gethostname().split('.')[0].lower()}.local"


def firewall_command(c, port):
    """The rule the phone needs, unless it is there already."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, RULES) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                rule = str(winreg.EnumValue(k, i)[1])
                if f"|Name={RULE}|" in rule and f"|LPort={port}|" in rule and "|Active=TRUE|" in rule:
                    return None
    except OSError:
        pass
    where = f"-InterfaceAlias '{c['iface']}'" if c["mode"] == "tunnel" else f"-RemoteAddress {c['subnet']}"
    return f"New-NetFirewallRule -DisplayName '{RULE}' -Direction Inbound -Action Allow -Protocol TCP -LocalPort {port} {where}"
