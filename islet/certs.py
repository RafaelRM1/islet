"""A certificate authority that exists only on this computer, for HTTPS on your own LAN.

It is name-constrained: even if the key leaked, a phone trusting it would reject
certificates for anything but private addresses and this computer's .local name.
"""
import datetime
import ipaddress
import json

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import paths
from .network import PRIVATE

DAYS = 800  # iOS rejects TLS server certificates valid for more than 825 days


def _pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def _build(subject, issuer, key, signer, extensions):
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(hours=1))
         .not_valid_after(now + datetime.timedelta(days=DAYS)))
    for ext, critical in extensions:
        b = b.add_extension(ext, critical)
    return b.sign(signer, hashes.SHA256())


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _fresh(path):
    try:
        cert = x509.load_pem_x509_certificate(path.read_bytes())
    except (OSError, ValueError):
        return None
    left = cert.not_valid_after.replace(tzinfo=datetime.timezone.utc) - datetime.datetime.now(datetime.timezone.utc)
    return cert if left > datetime.timedelta(days=14) else None


def ensure(ip, name, folder=None):
    """Return (chain path, key path, CA path, leaf fingerprint) valid for `ip` and `name`."""
    d = paths.private_dir(folder or paths.CONFIG / "tls")
    ca_path, ca_key_path, leaf_path, key_path, meta_path = (d / n for n in ("ca.crt", "ca.key", "server.crt", "server.key", "server.json"))
    ca, host = _fresh(ca_path), name or "islet.local"
    if ca is None or not ca_key_path.exists() or paths.read_json(meta_path, {}).get("name") != host:
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
        subject = _name(f"Islet on {host}")
        ca = _build(subject, subject, ca_key, ca_key, [
            (x509.BasicConstraints(ca=True, path_length=0), True),
            (x509.KeyUsage(False, False, False, False, False, True, True, False, False), True),
            (x509.NameConstraints([x509.IPAddress(n) for n in PRIVATE] + [x509.DNSName(host)], None), True),
            (ski, False)])
        paths.write_private(ca_key_path, _pem(ca_key))
        paths.write_private(ca_path, ca.public_bytes(serialization.Encoding.PEM))
        leaf_path.unlink(missing_ok=True)
    leaf = _fresh(leaf_path)
    if leaf is None or paths.read_json(meta_path, {}).get("ip") != ip:
        ca_key = serialization.load_pem_private_key(ca_key_path.read_bytes(), None)
        key = ec.generate_private_key(ec.SECP256R1())
        leaf = _build(_name(host), ca.subject, key, ca_key, [
            (x509.BasicConstraints(ca=False, path_length=None), True),
            (x509.KeyUsage(True, False, False, False, False, False, False, False, False), True),
            (x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False),
            (x509.SubjectAlternativeName([x509.DNSName(host), x509.IPAddress(ipaddress.ip_address(ip))]), False),
            (x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False),
            (x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)])
        paths.write_private(key_path, _pem(key))
        paths.write_private(leaf_path, leaf.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM))
        paths.write_private(meta_path, json.dumps({"ip": ip, "name": host}))
    return leaf_path, key_path, ca_path, leaf.fingerprint(hashes.SHA256()).hex(":").upper()
