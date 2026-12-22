import ssl
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509

from logs_service import tls


def names(path: Path) -> list[str]:
    cert = x509.load_pem_x509_certificate(path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return [str(entry.value) for entry in san]


def test_makes_authority_and_certificate_once(tmp_path: Path) -> None:
    files = tls.ensure(tmp_path, ("logs.example", "192.0.2.5"))
    assert names(files.cert)[:2] == ["logs.example", "192.0.2.5"]
    assert "127.0.0.1" in names(files.cert)
    ssl.create_default_context(cafile=str(files.ca)).load_verify_locations(str(files.ca))
    first = files.cert.read_bytes(), files.ca.read_bytes()
    tls.ensure(tmp_path, ("logs.example", "192.0.2.5"))
    assert (files.cert.read_bytes(), files.ca.read_bytes()) == first
    assert files.key.stat().st_mode & 0o077 == 0


def test_renews_the_certificate_not_the_authority(tmp_path: Path) -> None:
    files = tls.ensure(tmp_path, ())
    ca, cert = files.ca.read_bytes(), files.cert.read_bytes()
    later = datetime.now(UTC) + timedelta(days=tls.SERVER_DAYS - 10)
    tls.ensure(tmp_path, (), now=later)
    assert files.ca.read_bytes() == ca
    assert files.cert.read_bytes() != cert
    other = files.cert.read_bytes()
    tls.ensure(tmp_path, ("new.example",), now=later)
    assert files.cert.read_bytes() != other
