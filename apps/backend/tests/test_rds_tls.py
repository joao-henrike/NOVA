import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.core.config import Settings
from app.core.rds_tls import verified_rds_options

HOST = "nova.example123.us-east-1.rds.amazonaws.com"


@pytest.fixture(scope="module")
def ca_bundle() -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic NOVA test CA")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    return pem, hashlib.sha256(pem.encode("ascii")).hexdigest()


def test_verified_profile_materializes_exact_ca(ca_bundle: tuple[str, str]) -> None:
    pem, digest = ca_bundle
    options = verified_rds_options(HOST, pem, digest)
    assert options["sslmode"] == "verify-full"
    path = Path(options["sslrootcert"])
    assert path.read_bytes() == pem.encode("ascii")
    assert path.stat().st_mode & 0o077 == 0
    assert verified_rds_options(HOST, pem, digest) == options


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "nova.example.org", "nova.example.us-west-2.rds.amazonaws.com"])
def test_wrong_endpoint_rejected(host: str, ca_bundle: tuple[str, str]) -> None:
    with pytest.raises(RuntimeError):
        verified_rds_options(host, *ca_bundle)


def test_invalid_hash_and_certificate_rejected(ca_bundle: tuple[str, str]) -> None:
    pem, _ = ca_bundle
    with pytest.raises(RuntimeError):
        verified_rds_options(HOST, pem, "0" * 64)
    invalid = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"
    with pytest.raises(RuntimeError):
        verified_rds_options(HOST, invalid, hashlib.sha256(invalid.encode()).hexdigest())


def test_sqlalchemy_url_has_explicit_verified_options(ca_bundle: tuple[str, str]) -> None:
    pem, digest = ca_bundle
    settings = Settings(
        _env_file=None,
        database_url=None,
        db_host=HOST,
        db_name="nova",
        db_user="runtime",
        db_password="synthetic-only",
        db_rds_verify_full=True,
        db_rds_ca_bundle=pem,
        db_rds_ca_sha256=digest,
    )
    query = parse_qs(urlsplit(settings.sqlalchemy_database_url).query)
    assert query["sslmode"] == ["verify-full"]
    assert query["sslrootcert"] == [settings.rds_tls_options()["sslrootcert"]]
    settings.database_url = "postgresql+psycopg://example.invalid/nova?sslmode=disable"
    with pytest.raises(RuntimeError):
        _ = settings.sqlalchemy_database_url


def test_default_profile_preserved() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://localhost/nova",
        db_rds_verify_full=False,
    )
    assert settings.rds_tls_options() == {}
    assert settings.sqlalchemy_database_url == settings.database_url
