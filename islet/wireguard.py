"""Generate a two-device WireGuard tunnel: this computer and one iPhone. No account, no relay.

Only writes files in Islet's own settings folder. Turning the tunnel on needs root, so
the commands for that are printed for you to run.
"""
import base64
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from . import network, paths

PORT = 51820


def keypair():
    key = X25519PrivateKey.generate()
    raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode(), base64.b64encode(pub).decode()


def configs(endpoint, subnet):
    (pc_key, pc_pub), (phone_key, phone_pub) = keypair(), keypair()
    shared = base64.b64encode(secrets.token_bytes(32)).decode()
    pc = (f"[Interface]\nAddress = {subnet}.1/24\nListenPort = {PORT}\nPrivateKey = {pc_key}\n\n"
          f"[Peer]\n# iPhone\nPublicKey = {phone_pub}\nPresharedKey = {shared}\nAllowedIPs = {subnet}.2/32\n")
    # AllowedIPs is this computer only, so the phone's other traffic does not go through the tunnel.
    phone = (f"[Interface]\nAddress = {subnet}.2/32\nPrivateKey = {phone_key}\n\n"
             f"[Peer]\nPublicKey = {pc_pub}\nPresharedKey = {shared}\nAllowedIPs = {subnet}.1/32\nEndpoint = {endpoint}\nPersistentKeepalive = 25\n")
    return pc, phone


def run(endpoint):
    if not endpoint:
        lan = next((c for c in network.candidates() if c["mode"] == "lan"), None)
        if not lan:
            raise SystemExit("No local network found. Pass the address the phone should dial with --endpoint.")
        endpoint = lan["ip"]
    if ":" not in endpoint:
        endpoint = f"{endpoint}:{PORT}"
    folder = paths.private_dir(paths.CONFIG / "wireguard")
    pc_file, phone_file = folder / "islet.conf", folder / "iphone.conf"
    if pc_file.exists():
        raise SystemExit(f"{folder} already has a tunnel. Delete that folder first if you want new keys.")
    subnet = f"10.{secrets.randbelow(200) + 50}.{secrets.randbelow(254) + 1}"
    pc, phone = configs(endpoint, subnet)
    paths.write_private(pc_file, pc)
    paths.write_private(phone_file, phone)

    import qrcode
    q = qrcode.QRCode(border=2)
    q.add_data(phone)
    print("1. Install the WireGuard app on the iPhone, tap +, Create from QR code, and scan this.\n   It contains a private key, so do not share a picture of it.\n")
    q.print_ascii(invert=True)
    if paths.WINDOWS:
        steps = f"""Install WireGuard for Windows from https://www.wireguard.com/install, then run these in
PowerShell as administrator:

& "$env:ProgramFiles\\WireGuard\\wireguard.exe" /installtunnelservice "{pc_file}"
New-NetFirewallRule -DisplayName 'Islet tunnel' -Direction Inbound -Action Allow -Protocol UDP -LocalPort {PORT}
New-NetFirewallRule -DisplayName 'Islet phone' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8737 -InterfaceAlias islet"""
    else:
        steps = f"""sudo apt install wireguard
sudo install -m 600 {pc_file} /etc/wireguard/islet.conf
sudo systemctl enable --now wg-quick@islet
sudo ufw allow {PORT}/udp
sudo ufw allow in on islet to any port 8737 proto tcp"""
    print(f"""2. Turn the tunnel on here:

{steps}

3. On the island choose iPhone, then Private tunnel (islet).

The phone dials {endpoint}. A LAN address only works at home. To connect from anywhere,
forward UDP {PORT} on your router to this computer and use --endpoint with your public
address or a dynamic DNS name.""")
