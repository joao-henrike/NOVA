"""Explicit RDS trust profile for API, Alembic and one-shot role bootstrap."""

import atexit
import hashlib
import re
import ssl
import tempfile
from functools import lru_cache
from pathlib import Path

MAX_CA_BYTES = 16384


@lru_cache(maxsize=4)
def materialize_ca(pem: str, expected: str) -> str:
    if (
        not pem.isascii()
        or not 1 <= len(pem) <= MAX_CA_BYTES
        or not re.fullmatch(r"[0-9a-f]{64}", expected)
        or not re.fullmatch(
            r"(?:\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\s*)+",
            pem,
        )
        or hashlib.sha256(pem.encode("ascii")).hexdigest() != expected
    ):
        raise RuntimeError("Invalid or unreviewed RDS CA bundle.")
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=pem)
    except (ValueError, ssl.SSLError) as exc:
        raise RuntimeError("RDS CA certificate parsing failed.") from exc
    path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="nova-rds-ca-", suffix=".pem", delete=False) as stream:
            path = Path(stream.name)
            stream.write(pem.encode("ascii"))
        atexit.register(path.unlink, missing_ok=True)
        return str(path)
    except OSError as exc:
        if path is not None:
            path.unlink(missing_ok=True)
        raise RuntimeError("Cannot materialize RDS CA bundle.") from exc


def verified_rds_options(host: str, pem: str, expected: str) -> dict[str, str]:
    # Use the RDS DNS endpoint, not a raw IP or arbitrary alias. libpq
    # authenticates this hostname against the server certificate.
    if not re.fullmatch(
        r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.[a-z0-9]+\.us-east-1\.rds\.amazonaws\.com",
        host,
    ):
        raise RuntimeError("Verified RDS profile requires the regional database endpoint.")
    return {"sslmode": "verify-full", "sslrootcert": materialize_ca(pem, expected)}
