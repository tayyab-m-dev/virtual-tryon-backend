import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.security import decode_access_token
from app.models.user import User

settings = get_settings()

_VALID = {
    "username": "alice",
    "email": "Alice@Example.com ",
    "password": "sup3rSecret!",
}


def _register(client, **over):
    body = dict(_VALID)
    body.update(over)
    return client.post("/api/v1/auth/register", json=body)


def _login(client, email=None, password=None):
    return client.post(
        "/api/v1/auth/login",
        json={"email": email or _VALID["email"], "password": password or _VALID["password"]},
    )


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #
def test_register_success(client, db_session):
    resp = _register(client)
    assert resp.status_code == 201
    body = resp.json()
    assert body["username"] == "alice"
    assert body["email"] == "alice@example.com"  # normalized
    assert "password" not in body and "password_hash" not in body

    user = db_session.query(User).one()
    assert user.password_hash != _VALID["password"]
    assert user.password_hash.startswith("$argon2id$")


def test_register_duplicate_username(client):
    assert _register(client).status_code == 201
    dup = _register(client, email="other@example.com")
    assert dup.status_code == 409


def test_register_duplicate_email(client):
    assert _register(client).status_code == 201
    dup = _register(client, username="bob")
    assert dup.status_code == 409


def test_register_invalid_input(client):
    assert _register(client, username="ab").status_code == 422  # too short
    assert _register(client, email="not-an-email").status_code == 422
    assert _register(client, password="short").status_code == 422


def test_register_password_boundaries(client):
    assert _register(client, password="a" * 8).status_code == 201
    assert _register(client, username="bob", email="b@e.com", password="a" * 7).status_code == 422
    assert _register(client, username="carol", email="c@e.com", password="a" * 128).status_code == 201
    assert _register(client, username="dave", email="d@e.com", password="a" * 129).status_code == 422


def test_register_integrity_error_rolls_back(client, db_session, monkeypatch):
    def _boom():
        raise IntegrityError("dup", None, Exception("unique"))

    monkeypatch.setattr(db_session, "commit", _boom)
    resp = _register(client)
    assert resp.status_code == 409
    assert db_session.query(User).count() == 0  # rolled back


# --------------------------------------------------------------------------- #
# Login
# --------------------------------------------------------------------------- #
def test_login_success_returns_token(client):
    _register(client)
    resp = _login(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    assert body["access_token"]


def test_login_wrong_password(client):
    _register(client)
    resp = _login(client, password="wrongPassword!")
    assert resp.status_code == 401


def test_login_unknown_email(client):
    resp = _login(client, email="nobody@example.com")
    assert resp.status_code == 401


def test_login_generic_error(client):
    _register(client)
    a = _login(client, password="wrongPassword!").json()
    b = _login(client, email="nobody@example.com").json()
    assert a == b  # identical generic error


def test_token_payload_is_minimal(client):
    _register(client)
    token = _login(client).json()["access_token"]
    payload = decode_access_token(token)
    assert isinstance(payload["sub"], str)
    assert "exp" in payload and "iat" in payload
    for sensitive in ("email", "username", "password", "password_hash"):
        assert sensitive not in payload


# --------------------------------------------------------------------------- #
# Authenticated user (/me)
# --------------------------------------------------------------------------- #
def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_me_valid_token(client):
    _register(client)
    token = _login(client).json()["access_token"]
    resp = client.get("/api/v1/auth/me", headers=_auth(token))
    assert resp.status_code == 200
    assert resp.json()["username"] == "alice"


def test_me_missing_token(client):
    assert client.get("/api/v1/auth/me").status_code == 401


def test_me_malformed_token(client):
    assert client.get("/api/v1/auth/me", headers=_auth("not.a.jwt")).status_code == 401


def test_me_invalid_signature(client):
    bad = jwt.encode(
        {"sub": "1", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "the-wrong-secret-key-000000000000",
        algorithm=settings.ALGORITHM,
    )
    assert client.get("/api/v1/auth/me", headers=_auth(bad)).status_code == 401


def test_me_expired_token(client):
    _register(client)
    expired = jwt.encode(
        {"sub": "1", "iat": datetime.now(timezone.utc) - timedelta(hours=2),
         "exp": datetime.now(timezone.utc) - timedelta(hours=1)},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    assert client.get("/api/v1/auth/me", headers=_auth(expired)).status_code == 401


def test_me_invalid_subject(client):
    token = jwt.encode(
        {"sub": "not-an-int", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    assert client.get("/api/v1/auth/me", headers=_auth(token)).status_code == 401


def test_me_nonexistent_user(client):
    token = jwt.encode(
        {"sub": str(uuid.uuid4().int % 10**9), "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    assert client.get("/api/v1/auth/me", headers=_auth(token)).status_code == 401