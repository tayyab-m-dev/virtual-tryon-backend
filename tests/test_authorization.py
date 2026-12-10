import uuid

import pytest

from app.core.config import get_settings
from app.models.tryon_session import TryOnSession
from app.models.uploaded_image import UploadedImage
from app.services.session_service import hash_guest_token

TRYON = "/api/v1/tryon"
UPLOAD = "/api/v1/images/upload"


def _register_login(client, username, email, password="password123"):
    r = client.post(
        "/api/v1/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    assert r.status_code == 201, r.text
    tok = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert tok.status_code == 200, tok.text
    return tok.json()["access_token"]


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _tryon(client, valid_png, valid_jpeg, token=None):
    files = {
        "person_image": ("p.png", valid_png, "image/png"),
        "clothing_image": ("c.jpg", valid_jpeg, "image/jpeg"),
    }
    headers = _bearer(token) if token else {}
    return client.post(TRYON, files=files, headers=headers)


def _upload(client, session_id, valid_png, token=None, guest_token=None):
    headers = {}
    if token:
        headers.update(_bearer(token))
    if guest_token is not None:
        headers["X-Guest-Token"] = guest_token
    return client.post(
        UPLOAD,
        data={"session_id": str(session_id), "image_type": "person"},
        files={"file": ("p.png", valid_png, "image/png")},
        headers=headers,
    )


def _get_session(client, session_id, token=None, guest_token=None):
    headers = {}
    if token:
        headers.update(_bearer(token))
    if guest_token is not None:
        headers["X-Guest-Token"] = guest_token
    return client.get(f"{TRYON}/{session_id}", headers=headers)


# --------------------------------------------------------------------------- #
# Guest flow
# --------------------------------------------------------------------------- #
def test_guest_tryon_creates_guest_session(client, db_session, valid_png, valid_jpeg):
    resp = _tryon(client, valid_png, valid_jpeg)
    assert resp.status_code == 201
    body = resp.json()
    raw = body["guest_token"]
    assert isinstance(raw, str) and raw

    session = db_session.query(TryOnSession).filter_by(id=uuid.UUID(body["id"])).one()
    assert session.user_id is None
    assert session.guest_token_hash is not None
    assert session.guest_token_hash != raw  # only the hash is stored
    assert len(session.guest_token_hash) == 64
    assert session.guest_token_hash == hash_guest_token(raw)


def test_guest_upload_and_retrieve_with_token(client, valid_png, valid_jpeg):
    body = _tryon(client, valid_png, valid_jpeg).json()
    sid, tok = body["id"], body["guest_token"]

    up = _upload(client, uuid.UUID(sid), valid_png, guest_token=tok)
    assert up.status_code == 201

    got = _get_session(client, uuid.UUID(sid), guest_token=tok)
    assert got.status_code == 200
    assert "guest_token" not in got.json() or got.json()["guest_token"] is None
    assert tok not in got.text  # token never re-issued
    assert get_settings().UPLOAD_DIR not in got.text


def test_guest_missing_token_rejected(client, valid_png, valid_jpeg):
    body = _tryon(client, valid_png, valid_jpeg).json()
    sid = uuid.UUID(body["id"])
    assert _upload(client, sid, valid_png).status_code == 404
    assert _get_session(client, sid).status_code == 404


def test_guest_wrong_token_rejected(client, valid_png, valid_jpeg):
    body = _tryon(client, valid_png, valid_jpeg).json()
    sid = uuid.UUID(body["id"])
    assert _upload(client, sid, valid_png, guest_token="wrong").status_code == 404
    assert _get_session(client, sid, guest_token="wrong").status_code == 404


def test_guest_token_cannot_authorize_another_session(client, valid_png, valid_jpeg):
    a = _tryon(client, valid_png, valid_jpeg).json()
    b = _tryon(client, valid_png, valid_jpeg).json()
    # Token A must not open session B.
    assert _get_session(client, uuid.UUID(b["id"]), guest_token=a["guest_token"]).status_code == 404


# --------------------------------------------------------------------------- #
# Registered-user flow
# --------------------------------------------------------------------------- #
def test_user_tryon_sets_user_id_no_guest_token(client, db_session, valid_png, valid_jpeg):
    token = _register_login(client, "alice", "alice@example.com")
    resp = _tryon(client, valid_png, valid_jpeg, token=token)
    assert resp.status_code == 201
    body = resp.json()
    assert body["guest_token"] is None

    session = db_session.query(TryOnSession).filter_by(id=uuid.UUID(body["id"])).one()
    assert session.user_id is not None
    assert session.guest_token_hash is None


def test_owner_can_upload_and_retrieve(client, valid_png, valid_jpeg):
    token = _register_login(client, "alice", "alice@example.com")
    body = _tryon(client, valid_png, valid_jpeg, token=token).json()
    sid = uuid.UUID(body["id"])
    assert _upload(client, sid, valid_png, token=token).status_code == 201
    assert _get_session(client, sid, token=token).status_code == 200


def test_other_user_cannot_access(client, valid_png, valid_jpeg):
    token_a = _register_login(client, "alice", "alice@example.com")
    token_b = _register_login(client, "bob", "bob@example.com")
    sid = uuid.UUID(_tryon(client, valid_png, valid_jpeg, token=token_a).json()["id"])
    assert _upload(client, sid, valid_png, token=token_b).status_code == 404
    assert _get_session(client, sid, token=token_b).status_code == 404


def test_guest_token_cannot_access_user_session(client, valid_png, valid_jpeg):
    token = _register_login(client, "alice", "alice@example.com")
    sid = uuid.UUID(_tryon(client, valid_png, valid_jpeg, token=token).json()["id"])
    assert _get_session(client, sid, guest_token="anything").status_code == 404


def test_user_jwt_cannot_access_guest_session(client, valid_png, valid_jpeg):
    token = _register_login(client, "alice", "alice@example.com")
    guest = _tryon(client, valid_png, valid_jpeg).json()  # no token -> guest
    sid = uuid.UUID(guest["id"])
    assert _get_session(client, sid, token=token).status_code == 404
    assert _upload(client, sid, valid_png, token=token).status_code == 404


# --------------------------------------------------------------------------- #
# UUID substitution & no side effects
# --------------------------------------------------------------------------- #
def test_uuid_substitution_creates_no_side_effects(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    token_a = _register_login(client, "alice", "alice@example.com")
    sid = uuid.UUID(_tryon(client, valid_png, valid_jpeg, token=token_a).json()["id"])
    uploads_before = set(__import__("os").listdir(get_settings().UPLOAD_DIR))
    up_before = db_session.query(UploadedImage).count()

    # Wrong owner, no token, and a made-up UUID all fail with 404 and no writes.
    assert _upload(client, sid, valid_png).status_code == 404
    assert _upload(client, uuid.uuid4(), valid_png, guest_token="x").status_code == 404

    assert db_session.query(UploadedImage).count() == up_before
    assert set(__import__("os").listdir(get_settings().UPLOAD_DIR)) == uploads_before


# --------------------------------------------------------------------------- #
# Security & public routes
# --------------------------------------------------------------------------- #
def test_invalid_jwt_never_falls_back_to_guest(client, valid_png, valid_jpeg):
    bad = {"Authorization": "Bearer not.a.valid.token"}
    files = {
        "person_image": ("p.png", valid_png, "image/png"),
        "clothing_image": ("c.jpg", valid_jpeg, "image/jpeg"),
    }
    assert client.post(TRYON, files=files, headers=bad).status_code == 401


def test_categories_and_products_public(client):
    assert client.get("/api/v1/categories").status_code == 200
    assert client.get("/api/v1/products").status_code == 200


def test_no_hash_or_path_leaks(client, valid_png, valid_jpeg):
    body = _tryon(client, valid_png, valid_jpeg)
    text = body.text
    assert get_settings().UPLOAD_DIR not in text
    assert get_settings().RESULTS_DIR not in text
    # The stored hash must never appear in the response.
    from app.models.tryon_session import TryOnSession as _TS

    # (hash is 64 hex chars; ensure no 64-char hex token leaks)
    import re

    assert not re.search(r"\b[0-9a-f]{64}\b", text)


# --------------------------------------------------------------------------- #
# Phase C.2: optional-auth downgrade protection (POST /tryon)
# --------------------------------------------------------------------------- #
def _tryon_raw(client, headers, valid_png, valid_jpeg):
    files = {
        "person_image": ("p.png", valid_png, "image/png"),
        "clothing_image": ("c.jpg", valid_jpeg, "image/jpeg"),
    }
    return client.post(TRYON, files=files, headers=headers)


def _assert_no_side_effects(client, db_session, temp_storage, before_counts, before_files):
    from app.models.tryon_session import TryOnSession as _TS

    assert db_session.query(_TS).count() == before_counts
    import os

    assert set(os.listdir(get_settings().UPLOAD_DIR)) == before_files


def test_no_auth_header_allows_guest_creation(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    before_counts = db_session.query(TryOnSession).count()
    before_files = set(__import__("os").listdir(get_settings().UPLOAD_DIR))
    resp = _tryon_raw(client, {}, valid_png, valid_jpeg)
    assert resp.status_code == 201
    assert resp.json()["guest_token"]  # guest token issued


def test_valid_bearer_creates_registered_session(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    token = _register_login(client, "alice", "alice@example.com")
    resp = _tryon_raw(client, _bearer(token), valid_png, valid_jpeg)
    assert resp.status_code == 201
    body = resp.json()
    assert body["guest_token"] is None
    session = db_session.query(TryOnSession).filter_by(id=uuid.UUID(body["id"])).one()
    assert session.user_id is not None


def test_invalid_bearer_returns_401(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    before_counts = db_session.query(TryOnSession).count()
    before_files = set(__import__("os").listdir(get_settings().UPLOAD_DIR))
    resp = _tryon_raw(client, {"Authorization": "Bearer not.a.valid.token"}, valid_png, valid_jpeg)
    assert resp.status_code == 401
    _assert_no_side_effects(client, db_session, temp_storage, before_counts, before_files)


def test_basic_auth_returns_401(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    before_counts = db_session.query(TryOnSession).count()
    before_files = set(__import__("os").listdir(get_settings().UPLOAD_DIR))
    resp = _tryon_raw(client, {"Authorization": "Basic dXNlcjpwYXNz"}, valid_png, valid_jpeg)
    assert resp.status_code == 401
    _assert_no_side_effects(client, db_session, temp_storage, before_counts, before_files)


def test_empty_authorization_returns_401(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    before_counts = db_session.query(TryOnSession).count()
    before_files = set(__import__("os").listdir(get_settings().UPLOAD_DIR))
    resp = _tryon_raw(client, {"Authorization": ""}, valid_png, valid_jpeg)
    assert resp.status_code == 401
    _assert_no_side_effects(client, db_session, temp_storage, before_counts, before_files)


def test_bearer_without_credentials_returns_401(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    before_counts = db_session.query(TryOnSession).count()
    before_files = set(__import__("os").listdir(get_settings().UPLOAD_DIR))
    resp = _tryon_raw(client, {"Authorization": "Bearer"}, valid_png, valid_jpeg)
    assert resp.status_code == 401
    _assert_no_side_effects(client, db_session, temp_storage, before_counts, before_files)


def test_malformed_present_header_returns_401(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    before_counts = db_session.query(TryOnSession).count()
    before_files = set(__import__("os").listdir(get_settings().UPLOAD_DIR))
    resp = _tryon_raw(client, {"Authorization": "Token abc"}, valid_png, valid_jpeg)
    assert resp.status_code == 401
    _assert_no_side_effects(client, db_session, temp_storage, before_counts, before_files)