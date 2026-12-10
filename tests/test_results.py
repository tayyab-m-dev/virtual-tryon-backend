import os
import uuid

import pytest

from app.core.config import get_settings
from app.models.generated_result import GeneratedResult
from app.models.tryon_session import TryOnSession

RESULTS = "/api/v1/results"
TRYON = "/api/v1/tryon"


def _register_login(client, username, email, password="password123"):
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    tok = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return tok.json()["access_token"]


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _tryon(client, valid_png, valid_jpeg, token=None):
    files = {
        "person_image": ("p.png", valid_png, "image/png"),
        "clothing_image": ("c.jpg", valid_jpeg, "image/jpeg"),
    }
    headers = _bearer(token) if token else {}
    return client.post(TRYON, files=files, headers=headers).json()


def _get(client, result_id, token=None, guest_token=None):
    headers = {}
    if token:
        headers.update(_bearer(token))
    if guest_token is not None:
        headers["X-Guest-Token"] = guest_token
    return client.get(f"{RESULTS}/{result_id}", headers=headers)


def _write_result_file(name, data):
    path = os.path.join(get_settings().RESULTS_DIR, name)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def _seed_result(db_session, status, result_path, user_id=None, guest_hash=None):
    s = TryOnSession(user_id=user_id, status=status, guest_token_hash=guest_hash)
    db_session.add(s)
    db_session.flush()
    r = GeneratedResult(session_id=s.id, result_path=result_path, status=status)
    db_session.add(r)
    db_session.flush()
    return r


# --------------------------------------------------------------------------- #
# Registered users
# --------------------------------------------------------------------------- #
def test_owner_retrieves_completed_result(client, valid_png, valid_jpeg):
    token = _register_login(client, "alice", "alice@example.com")
    body = _tryon(client, valid_png, valid_jpeg, token=token)
    rid = body["result"]["id"]
    assert body["result"]["result_url"] == f"/api/v1/results/{rid}"

    resp = _get(client, rid, token=token)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["cache-control"] == "private, no-store"
    assert "inline" in resp.headers["content-disposition"]
    assert resp.content  # non-empty image bytes


def test_other_user_jwt_404(client, valid_png, valid_jpeg):
    token_a = _register_login(client, "alice", "alice@example.com")
    token_b = _register_login(client, "bob", "bob@example.com")
    rid = _tryon(client, valid_png, valid_jpeg, token=token_a)["result"]["id"]
    assert _get(client, rid, token=token_b).status_code == 404


def test_no_credentials_404(client, valid_png, valid_jpeg):
    rid = _tryon(client, valid_png, valid_jpeg)["result"]["id"]
    assert _get(client, rid).status_code == 404


def test_invalid_bearer_401(client, valid_png, valid_jpeg):
    rid = _tryon(client, valid_png, valid_jpeg)["result"]["id"]
    resp = _get(client, rid, token="not.a.valid.token")
    assert resp.status_code == 401


# --------------------------------------------------------------------------- #
# Guests
# --------------------------------------------------------------------------- #
def test_guest_correct_token_200(client, valid_png, valid_jpeg):
    body = _tryon(client, valid_png, valid_jpeg)  # guest
    rid, tok = body["result"]["id"], body["guest_token"]
    resp = _get(client, rid, guest_token=tok)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"


def test_guest_missing_token_404(client, valid_png, valid_jpeg):
    rid = _tryon(client, valid_png, valid_jpeg)["result"]["id"]
    assert _get(client, rid).status_code == 404


def test_guest_incorrect_token_404(client, valid_png, valid_jpeg):
    rid = _tryon(client, valid_png, valid_jpeg)["result"]["id"]
    assert _get(client, rid, guest_token="wrong").status_code == 404


def test_guest_token_for_another_session_404(client, valid_png, valid_jpeg):
    a = _tryon(client, valid_png, valid_jpeg)
    b = _tryon(client, valid_png, valid_jpeg)
    rid_b, tok_a = b["result"]["id"], a["guest_token"]
    assert _get(client, rid_b, guest_token=tok_a).status_code == 404


def test_authenticated_user_on_guest_result_404(client, valid_png, valid_jpeg):
    token = _register_login(client, "alice", "alice@example.com")
    rid = _tryon(client, valid_png, valid_jpeg)["result"]["id"]  # guest result
    assert _get(client, rid, token=token).status_code == 404


# --------------------------------------------------------------------------- #
# Result state & storage
# --------------------------------------------------------------------------- #
def test_nonexistent_result_404(client):
    assert _get(client, uuid.uuid4()).status_code == 404


def test_pending_result_not_served(client, db_session, temp_storage, valid_png):
    name = f"{uuid.uuid4().hex}.png"
    _write_result_file(name, valid_png)
    r = _seed_result(db_session, "pending", name)
    assert _get(client, r.id).status_code == 404


def test_failed_result_not_served(client, db_session, temp_storage, valid_png):
    name = f"{uuid.uuid4().hex}.png"
    _write_result_file(name, valid_png)
    r = _seed_result(db_session, "failed", name)
    assert _get(client, r.id).status_code == 404


def test_missing_physical_file_404(client, db_session, temp_storage):
    r = _seed_result(db_session, "completed", f"{uuid.uuid4().hex}.png")
    assert _get(client, r.id).status_code == 404


def test_traversal_path_rejected(client, db_session, temp_storage, valid_png):
    r = _seed_result(db_session, "completed", "../evil.png")
    assert _get(client, r.id).status_code == 404


def test_absolute_path_rejected(client, db_session, temp_storage, valid_png):
    abs_path = os.path.abspath(os.path.join(get_settings().RESULTS_DIR, "x.png"))
    r = _seed_result(db_session, "completed", abs_path)
    assert _get(client, r.id).status_code == 404


def test_symlink_escape_rejected(client, db_session, temp_storage, valid_png, monkeypatch):
    name = f"{uuid.uuid4().hex}.png"
    _write_result_file(name, valid_png)
    r = _seed_result(db_session, "completed", name)
    # Force the symlink guard regardless of platform symlink privileges.
    monkeypatch.setattr("app.api.v1.results.os.path.islink", lambda _p: True)
    assert _get(client, r.id).status_code == 404


def test_unsupported_extension_rejected(client, db_session, temp_storage, valid_png):
    name = f"{uuid.uuid4().hex}.gif"
    _write_result_file(name, valid_png)
    r = _seed_result(db_session, "completed", name)
    assert _get(client, r.id).status_code == 404


# --------------------------------------------------------------------------- #
# Response correctness & leaks
# --------------------------------------------------------------------------- #
def test_retrieval_never_returns_guest_token_or_paths(client, valid_png, valid_jpeg):
    body = _tryon(client, valid_png, valid_jpeg)
    rid, tok = body["result"]["id"], body["guest_token"]
    resp = _get(client, rid, guest_token=tok)
    assert resp.status_code == 200
    assert tok not in resp.text
    assert get_settings().RESULTS_DIR not in resp.text
    import re

    assert not re.search(r"\b[0-9a-f]{64}\b", resp.text)


def test_unauthorized_get_has_no_side_effects(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    rid = _tryon(client, valid_png, valid_jpeg)["result"]["id"]
    results_before = set(os.listdir(get_settings().RESULTS_DIR))
    rows_before = db_session.query(GeneratedResult).count()
    assert _get(client, rid).status_code == 404
    assert db_session.query(GeneratedResult).count() == rows_before
    assert set(os.listdir(get_settings().RESULTS_DIR)) == results_before