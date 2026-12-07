from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import jwt
import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.core.security import create_access_token, decode_access_token

OLD = "a" * 64
NEW = "b" * 64
NOW = 1_800_000_000


def configuration(primary: str, secondary: str | None = None, until: str | None = None) -> Settings:
    return Settings(
        _env_file=None,
        auth_jwt_secret_key=primary,
        auth_jwt_secondary_key=secondary,
        auth_jwt_secondary_until=until,
    )


def test_two_phase_rollover_and_retirement() -> None:
    user, session = uuid4(), uuid4()
    deadline = str(NOW + 3600)
    with patch("app.core.config.time", return_value=NOW):
        with patch("app.core.security.settings", configuration(OLD)):
            original, _ = create_access_token(user, session)
        with patch("app.core.security.settings", configuration(OLD, NEW, deadline)):
            prestaged, _ = create_access_token(user, session)
        with patch("app.core.security.settings", configuration(NEW, OLD, deadline)):
            assert decode_access_token(original) == (user, session)
            assert decode_access_token(prestaged) == (user, session)
            promoted, _ = create_access_token(user, session)
        with patch("app.core.security.settings", configuration(OLD, NEW, deadline)):
            assert decode_access_token(promoted) == (user, session)
        with patch("app.core.security.settings", configuration(NEW)):
            assert decode_access_token(promoted) == (user, session)
            with pytest.raises(HTTPException):
                decode_access_token(original)


def test_secondary_deadline_is_enforced() -> None:
    with patch("app.core.security.settings", configuration(OLD)):
        original, _ = create_access_token(uuid4(), uuid4())
    with patch("app.core.config.time", return_value=NOW):
        with patch("app.core.security.settings", configuration(NEW, OLD, str(NOW))):
            active, _ = create_access_token(uuid4(), uuid4())
            assert decode_access_token(active)
            with pytest.raises(HTTPException):
                decode_access_token(original)


@pytest.mark.parametrize(
    ("key", "deadline"),
    [(OLD, None), (None, str(NOW + 300)), ("short", str(NOW + 300)),
     (NEW, str(NOW + 300)), (OLD, "invalid"), (OLD, str(NOW + 86401))],
)
def test_bad_rotation_configuration_is_rejected(key: str | None, deadline: str | None) -> None:
    with patch("app.core.config.time", return_value=NOW):
        with patch("app.core.security.settings", configuration(NEW, key, deadline)):
            with pytest.raises(RuntimeError):
                create_access_token(uuid4(), uuid4())
            with pytest.raises(HTTPException):
                decode_access_token("invalid")


def test_secondary_does_not_relax_claim_checks() -> None:
    with patch("app.core.config.time", return_value=NOW):
        with patch("app.core.security.settings", configuration(NEW, OLD, str(NOW + 300))):
            token, _ = create_access_token(uuid4(), uuid4())
            claims = jwt.decode(token, options={"verify_signature": False})
            for field, value in (
                ("iss", "wrong"),
                ("aud", "wrong"),
                ("exp", datetime.now(UTC) - timedelta(seconds=1)),
            ):
                invalid = jwt.encode({**claims, field: value}, OLD, algorithm="HS256")
                with pytest.raises(HTTPException):
                    decode_access_token(invalid)
