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

BASE = "/api/v1/products"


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


def _img(fmt):
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (5, 6, 7)).save(buf, format=fmt)
    return buf.getvalue()


def _seed(db_session, product_id, stored_name):
    rec = ProductImage(product_id=product_id, image_path=stored_name)
    db_session.add(rec)
    db_session.flush()
    return rec


def _write(d, name, data):
    with open(os.path.join(d, name), "wb") as fh:
        fh.write(data)


def _url(pid, iid):
    return f"{BASE}/{pid}/images/{iid}"


# --------------------------------------------------------------------------- #
# Success + headers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "ext,fmt,media",
    [
        ("jpg", "JPEG", "image/jpeg"),
        ("png", "PNG", "image/png"),
        ("webp", "WEBP", "image/webp"),
    ],
)
def test_valid_image_served(client, db_session, env, ext, fmt, media):
    name = f"{uuid.uuid4().hex}.{ext}"
    data = _img(fmt)
    _write(env["dir"], name, data)
    rec = _seed(db_session, env["product"].id, name)

    resp = client.get(_url(env["product"].id, rec.id))
    assert resp.status_code == 200
    assert resp.headers["content-type"] == media
    assert "inline" in resp.headers["content-disposition"]
    assert resp.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert resp.content == data


def test_no_auth_required(client, db_session, env):
    name = f"{uuid.uuid4().hex}.png"
    _write(env["dir"], name, _img("PNG"))
    rec = _seed(db_session, env["product"].id, name)
    assert client.get(_url(env["product"].id, rec.id)).status_code == 200


# --------------------------------------------------------------------------- #
# Not found / mismatch
# --------------------------------------------------------------------------- #
def test_missing_record_404(client, env):
    assert client.get(_url(env["product"].id, 999999)).status_code == 404


def test_missing_file_404(client, db_session, env):
    rec = _seed(db_session, env["product"].id, f"{uuid.uuid4().hex}.png")
    assert client.get(_url(env["product"].id, rec.id)).status_code == 404


def test_wrong_product_404(client, db_session, env):
    name = f"{uuid.uuid4().hex}.png"
    _write(env["dir"], name, _img("PNG"))
    rec = _seed(db_session, env["product"].id, name)
    assert client.get(_url(env["product"].id + 12345, rec.id)).status_code == 404


# --------------------------------------------------------------------------- #
# Unsafe stored paths
# --------------------------------------------------------------------------- #
def test_traversal_path_404(client, db_session, env):
    rec = _seed(db_session, env["product"].id, "../evil.png")
    assert client.get(_url(env["product"].id, rec.id)).status_code == 404


def test_absolute_path_404(client, db_session, env):
    abs_path = os.path.abspath(os.path.join(env["dir"], "x.png"))
    rec = _seed(db_session, env["product"].id, abs_path)
    assert client.get(_url(env["product"].id, rec.id)).status_code == 404


def test_symlink_escape_404(client, db_session, env, monkeypatch):
    name = f"{uuid.uuid4().hex}.png"
    _write(env["dir"], name, _img("PNG"))
    rec = _seed(db_session, env["product"].id, name)
    monkeypatch.setattr("app.api.v1.product_images.os.path.islink", lambda _p: True)
    assert client.get(_url(env["product"].id, rec.id)).status_code == 404


def test_unsupported_extension_404(client, db_session, env):
    name = f"{uuid.uuid4().hex}.gif"
    _write(env["dir"], name, _img("PNG"))
    rec = _seed(db_session, env["product"].id, name)
    assert client.get(_url(env["product"].id, rec.id)).status_code == 404


def test_invalid_stored_filename_404(client, db_session, env):
    rec = _seed(db_session, env["product"].id, "not-a-uuid.png")
    assert client.get(_url(env["product"].id, rec.id)).status_code == 404


# --------------------------------------------------------------------------- #
# No leaks / no side effects
# --------------------------------------------------------------------------- #
def test_no_path_leak(client, db_session, env):
    name = f"{uuid.uuid4().hex}.png"
    _write(env["dir"], name, _img("PNG"))
    rec = _seed(db_session, env["product"].id, name)
    resp = client.get(_url(env["product"].id, rec.id))
    assert env["settings"].PRODUCT_IMAGE_DIR not in resp.text
    assert name not in resp.text


def test_failed_retrieval_no_side_effects(client, db_session, env):
    before = set(os.listdir(env["dir"]))
    rows = db_session.query(ProductImage).count()
    assert client.get(_url(env["product"].id, 424242)).status_code == 404
    assert db_session.query(ProductImage).count() == rows
    assert set(os.listdir(env["dir"])) == before


# --------------------------------------------------------------------------- #
# E.3 upload URL round-trip
# --------------------------------------------------------------------------- #
def test_upload_url_retrieves_image(client, db_session, env):
    admin = User(
        username=f"a{uuid.uuid4().hex[:8]}",
        email="admin@example.com",
        password_hash=hash_password("password123"),
        is_admin=True,
    )
    db_session.add(admin)
    db_session.flush()
    token = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@example.com", "password": "password123"},
    ).json()["access_token"]

    up = client.post(
        f"/api/v1/admin/products/{env['product'].id}/images",
        files={"file": ("x.png", _img("PNG"), "image/png")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert up.status_code == 201
    url = up.json()["image_url"]

    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"