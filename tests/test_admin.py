import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_admin
from app.core.security import hash_password
from app.database.connection import get_db
from app.models.user import User


def _admin_app(db_session):
    app = FastAPI()

    @app.get("/admin-only")
    def _protected(user: User = Depends(get_current_admin)):
        return {"id": user.id, "is_admin": user.is_admin}

    def _override():
        yield db_session

    app.dependency_overrides[get_db] = _override
    return TestClient(app)


def _register(client, username, email, password="password123", **extra):
    body = {"username": username, "email": email, "password": password}
    body.update(extra)
    return client.post("/api/v1/auth/register", json=body)


def _login(client, email, password="password123"):
    return client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    ).json()["access_token"]


def _seed_user(db_session, username, email, is_admin, password="password123"):
    u = User(
        username=username,
        email=email,
        password_hash=hash_password(password),
        is_admin=is_admin,
    )
    db_session.add(u)
    db_session.flush()
    return u


# --------------------------------------------------------------------------- #
# Defaults
# --------------------------------------------------------------------------- #
def test_new_registration_is_not_admin(client, db_session):
    resp = _register(client, "alice", "alice@example.com")
    assert resp.status_code == 201
    user = db_session.query(User).filter_by(username="alice").one()
    assert user.is_admin is False


def test_existing_user_defaults_non_admin(db_session):
    u = User(
        username="legacy",
        email="legacy@example.com",
        password_hash=hash_password("password123"),
    )
    db_session.add(u)
    db_session.flush()
    assert u.is_admin is False  # server_default/default applies


def test_registration_cannot_self_promote(client, db_session):
    resp = _register(
        client, "mallory", "mallory@example.com", is_admin=True, role="admin"
    )
    assert resp.status_code == 201
    user = db_session.query(User).filter_by(username="mallory").one()
    assert user.is_admin is False  # payload cannot set is_admin
    assert "is_admin" not in resp.json()  # not exposed


# --------------------------------------------------------------------------- #
# get_current_admin behavior
# --------------------------------------------------------------------------- #
def test_unauthenticated_admin_route_401(db_session):
    c = _admin_app(db_session)
    assert c.get("/admin-only").status_code == 401


def test_invalid_jwt_admin_route_401(db_session):
    c = _admin_app(db_session)
    resp = c.get("/admin-only", headers={"Authorization": "Bearer not.a.token"})
    assert resp.status_code == 401


def test_non_admin_forbidden_403(client, db_session):
    _register(client, "alice", "alice@example.com")
    token = _login(client, "alice@example.com")
    c = _admin_app(db_session)
    resp = c.get("/admin-only", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403


def test_admin_allowed(client, db_session):
    _seed_user(db_session, "root", "root@example.com", is_admin=True)
    token = _login(client, "root@example.com")
    c = _admin_app(db_session)
    resp = c.get("/admin-only", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["is_admin"] is True


def test_existing_auth_flow_unchanged(client):
    assert _register(client, "alice", "alice@example.com").status_code == 201
    token = _login(client, "alice@example.com")
    assert token
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200