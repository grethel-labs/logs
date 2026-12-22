"""HTTPS without certificates from elsewhere: an authority of this installation and the
server certificate it signs, kept in ``<data dir>/tls``. Clients trust the authority
(``logs-service connection`` prints it), so the certificate can be renewed without
touching them. (The same approach as grethel-labs/advisories.)"""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_DAYS = 3650
SERVER_DAYS = 825
RENEW_BEFORE_DAYS = 60
_HOST = re.compile(
    r"(?=.{1,253}\Z)[A-Za-z0-9][A-Za-z0-9-]{0,62}(\.[A-Za-z0-9][A-Za-z0-9-]{0,62})*\Z"
)


class TlsError(ValueError):
    """A name of the certificate is not usable."""


@dataclass(frozen=True)
class Files:
    folder: Path

    @property
    def ca(self) -> Path:
        return self.folder / "ca.crt"

    @property
    def ca_key(self) -> Path:
        return self.folder / "ca.key"

    @property
    def cert(self) -> Path:
        return self.folder / "tls.crt"

    @property
    def key(self) -> Path:
        return self.folder / "tls.key"


def _names(given: tuple[str, ...]) -> list[x509.GeneralName]:
    """The given names, then the loopback names."""
    found: list[x509.GeneralName] = []
    for name in (*given, "localhost", "127.0.0.1", "::1"):
        entry: x509.GeneralName
        try:
            entry = x509.IPAddress(ipaddress.ip_address(name))
        except ValueError:
            if not _HOST.match(name):
                raise TlsError(f"{name!r} is neither an IP address nor a host name") from None
            entry = x509.DNSName(name.lower())
        if entry not in found:
            found.append(entry)
    return found


def _write(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _key_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _certificate(
    subject: x509.Name,
    issuer: x509.Name,
    public: ec.EllipticCurvePublicKey,
    signer: ec.EllipticCurvePrivateKey,
    now: datetime,
    days: int,
    extensions: list[tuple[x509.ExtensionType, bool]],
) -> bytes:
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(public)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
    )
    for extension, critical in extensions:
        builder = builder.add_extension(extension, critical=critical)
    return builder.sign(signer, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


def _usage(*allowed: str) -> x509.KeyUsage:
    names = (
        "digital_signature", "content_commitment", "key_encipherment", "data_encipherment",
        "key_agreement", "key_cert_sign", "crl_sign", "encipher_only", "decipher_only",
    )  # fmt: skip
    return x509.KeyUsage(**{name: name in allowed for name in names})


def _authority(files: Files, now: datetime) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, f"logs authority {secrets.token_hex(4)}")]
    )
    _write(files.ca_key, _key_bytes(key))
    _write(
        files.ca,
        _certificate(
            name, name, key.public_key(), key, now, CA_DAYS,
            [
                (x509.BasicConstraints(ca=True, path_length=0), True),
                (_usage("key_cert_sign", "crl_sign"), True),
                (x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False),
            ],
        ),
    )  # fmt: skip


def _server(files: Files, names: list[x509.GeneralName], now: datetime) -> None:
    ca = x509.load_pem_x509_certificate(files.ca.read_bytes())
    ca_key = serialization.load_pem_private_key(files.ca_key.read_bytes(), password=None)
    assert isinstance(ca_key, ec.EllipticCurvePrivateKey)  # noqa: S101
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "logs")])
    cert = _certificate(
        subject, ca.subject, key.public_key(), ca_key, now, SERVER_DAYS,
        [
            (x509.SubjectAlternativeName(names), False),
            (x509.BasicConstraints(ca=False, path_length=None), True),
            (_usage("digital_signature"), True),
            (x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False),
            (x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False),
        ],
    )  # fmt: skip
    _write(files.key, _key_bytes(key))
    _write(files.cert, cert)


def _current(files: Files, names: list[x509.GeneralName], now: datetime) -> bool:
    if not (files.cert.exists() and files.key.exists()):
        return False
    cert = x509.load_pem_x509_certificate(files.cert.read_bytes())
    have = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return list(have) == names and cert.not_valid_after_utc - now > timedelta(
        days=RENEW_BEFORE_DAYS
    )


def ensure(data_dir: Path, names: tuple[str, ...], now: datetime | None = None) -> Files:
    """Make the authority once; make the server certificate when it is missing, its names
    changed or it ends soon."""
    now = now or datetime.now(UTC)
    files = Files(data_dir / "tls")
    files.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    wanted = _names(names)
    if not (files.ca.exists() and files.ca_key.exists()):
        _authority(files, now)
        files.cert.unlink(missing_ok=True)
    if not _current(files, wanted, now):
        _server(files, wanted, now)
    return files
