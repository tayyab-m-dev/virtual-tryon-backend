import io
import os
import uuid

import pytest
from PIL import Image

from app.core.config import get_settings
from app.core.security import hash_password
from app.models.category import Category
from app.models.product import Product
from app.models.product_image import ProductImage
from app.models.user import User

ENDPOINT = "/api/v1/admin/products/{pid}/images"


@pytest.fixture
def env(db_session, tmp_path):
    settings = get_settings()
    pdir = tmp_path / "product_images"
    pdir.mkdir()
    original = settings.PRODUCT_IMAGE_DIR
    settings.PRODUCT_IMAGE_DIR = str(pdir)
    try:
        cat = Category(name=f"cat-{uuid.uuid4().hex[:8]}")
        db_session.add(cat)
        db_session.flush()
        product = Product(name="prod", category_id=cat.id, price=10)
        db_session.add(product)
        db_session.flush()
        yield {"dir": pdir, "product": product, "settings": settings}
    finally:
        settings.PRODUCT_IMAGE_DIR = original


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (1, 2, 3)).save(buf, format="PNG")
    return buf.getvalue()


def _files(d):
    return set(os.listdir(d))


def _seed_admin(db_session, email="admin@example.com", is_admin=True):
    u = User(
        username=f"u{uuid.uuid4().hex[:8]}",
        email=email,
        password_hash=hash_password("password123"),
        is_admin=is_admin,
    )
    db_session.add(u)
    db_session.flush()
    return u


def _login(client, email, password="password123"):
    return client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    ).json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _upload(client, pid, data, filename="x.png", content_type="image/png", token=None):
    return client.post(
        ENDPOINT.format(pid=pid),
        files={"file": (filename, data, content_type)},
        headers=_auth(token) if token else {},
    )


# --------------------------------------------------------------------------- #
# Success
# --------------------------------------------------------------------------- #
def test_admin_upload_success(client, db_session, env):
    _seed_admin(db_session)
    token = _login(client, "admin@example.com")
    before = _files(env["dir"])

    resp = _upload(client, env["product"].id, _png(), token=token)

    assert resp.status_code == 201
    body = resp.json()
    assert body["product_id"] == env["product"].id
    assert body["image_url"] == f"/api/v1/products/{env['product'].id}/images/{body['id']}"
    assert "created_at" in body
    assert env["settings"].PRODUCT_IMAGE_DIR not in resp.text  # no physical path

    records = db_session.query(ProductImage).filter_by(product_id=env["product"].id).all()
    assert len(records) == 1
    new_files = _files(env["dir"]) - before
    assert len(new_files) == 1  # stored only in PRODUCT_IMAGE_DIR


# --------------------------------------------------------------------------- #
# Authorization
# --------------------------------------------------------------------------- #
def test_non_admin_forbidden(client, db_session, env):
    _seed_admin(db_session, email="user@example.com", is_admin=False)
    token = _login(client, "user@example.com")
    assert _upload(client, env["product"].id, _png(), token=token).status_code == 403


def test_unauthenticated_401(client, env):
    assert _upload(client, env["product"].id, _png()).status_code == 401


def test_invalid_bearer_401(client, env):
    resp = _upload(client, env["product"].id, _png(), token="not.a.token")
    assert resp.status_code == 401


def test_nonexistent_product_404(client, db_session, env):
    _seed_admin(db_session)
    token = _login(client, "admin@example.com")
    assert _upload(client, 999999, _png(), token=token).status_code == 404


# --------------------------------------------------------------------------- #
# Validation & scanning
# --------------------------------------------------------------------------- #
def test_invalid_extension_400(client, db_session, env):
    _seed_admin(db_session)
    token = _login(client, "admin@example.com")
    resp = _upload(client, env["product"].id, _png(), filename="x.gif", content_type="image/gif", token=token)
    assert resp.status_code == 400
    assert db_session.query(ProductImage).count() == 0
    assert _files(env["dir"]) == set()


def test_corrupt_image_400(client, db_session, env):
    _seed_admin(db_session)
    token = _login(client, "admin@example.com")
    resp = _upload(client, env["product"].id, b"\x89PNG\r\n\x1a\nbad", token=token)
    assert resp.status_code == 400
    assert db_session.query(ProductImage).count() == 0


def test_oversized_413(client, db_session, env):
    _seed_admin(db_session)
    token = _login(client, "admin@example.com")
    original = env["settings"].MAX_FILE_SIZE_MB
    env["settings"].MAX_FILE_SIZE_MB = 0.0001
    try:
        big = b"\x89PNG\r\n\x1a\n" + b"0" * 4096
        resp = _upload(client, env["product"].id, big, token=token)
        assert resp.status_code == 413
    finally:
        env["settings"].MAX_FILE_SIZE_MB = original
    assert db_session.query(ProductImage).count() == 0
    assert _files(env["dir"]) == set()


def test_malware_detected_cleanup(client, db_session, env, monkeypatch):
    _seed_admin(db_session)
    token = _login(client, "admin@example.com")
    monkeypatch.setattr("app.api.v1.admin.scan_file", lambda _p: False)
    before = _files(env["dir"])
    resp = _upload(client, env["product"].id, _png(), token=token)
    assert resp.status_code == 400
    assert db_session.query(ProductImage).count() == 0
    assert _files(env["dir"]) == before  # stored file removed


def test_scanner_unavailable_cleanup(client, db_session, env, monkeypatch):
    from app.services.malware_scanner import MalwareScanUnavailableError

    _seed_admin(db_session)
    token = _login(client, "admin@example.com")

    def _boom(_p):
        raise MalwareScanUnavailableError("unavailable")

    monkeypatch.setattr("app.api.v1.admin.scan_file", _boom)
    before = _files(env["dir"])
    resp = _upload(client, env["product"].id, _png(), token=token)
    assert resp.status_code == 503
    assert db_session.query(ProductImage).count() == 0
    assert _files(env["dir"]) == before


def test_db_commit_failure_cleanup(client, db_session, env, monkeypatch):
    _seed_admin(db_session)
    token = _login(client, "admin@example.com")
    before = _files(env["dir"])

    def _boom():
        raise RuntimeError("commit boom")

    monkeypatch.setattr(db_session, "commit", _boom)
    with pytest.raises(RuntimeError, match="commit boom"):
        _upload(client, env["product"].id, _png(), token=token)
    assert _files(env["dir"]) == before  # file removed
    assert db_session.query(ProductImage).count() == 0