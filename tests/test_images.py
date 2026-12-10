import io
import os
import uuid

import pytest
from PIL import Image
from sqlalchemy import text

from app.core.config import get_settings
from app.models.tryon_session import TryOnSession
from app.models.uploaded_image import UploadedImage
from app.services.malware_scanner import MalwareScanUnavailableError
from app.services.session_service import hash_guest_token

ENDPOINT = "/api/v1/images/upload"

# Fixed guest token used by the ownership-aware upload helper below.
_GUEST_TOKEN = "test-guest-token-for-images-suite"


def _files_in_uploads():
    settings = get_settings()
    return set(os.listdir(settings.UPLOAD_DIR)) - {".gitkeep"}


def _make_session(db_session):
    s = TryOnSession(
        user_id=None, status="pending", guest_token_hash=hash_guest_token(_GUEST_TOKEN)
    )
    db_session.add(s)
    db_session.flush()
    return s


def _upload(client, session_id, image_type, filename, data, content_type):
    return client.post(
        ENDPOINT,
        data={"session_id": str(session_id), "image_type": image_type},
        files={"file": (filename, data, content_type)},
        headers={"X-Guest-Token": _GUEST_TOKEN},
    )


# --------------------------------------------------------------------------- #
# Successful uploads
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "fixture_name,filename,content_type",
    [
        ("valid_jpeg", "photo.jpg", "image/jpeg"),
        ("valid_png", "photo.png", "image/png"),
        ("valid_webp", "photo.webp", "image/webp"),
    ],
)
def test_valid_uploads(client, db_session, temp_storage, fixture_name, filename, content_type, request):
    data = request.getfixturevalue(fixture_name)
    session = _make_session(db_session)
    before = _files_in_uploads()

    resp = _upload(client, session.id, "person", filename, data, content_type)

    assert resp.status_code == 201
    body = resp.json()
    assert set(body.keys()) == {"id", "image_type", "status", "created_at"}
    # Valid UUID
    uuid.UUID(body["id"])
    assert body["image_type"] == "person"

    # DB record correct
    rec = db_session.query(UploadedImage).filter_by(id=uuid.UUID(body["id"])).one()
    assert rec.session_id == session.id
    assert rec.image_type == "person"

    # Stored in temp uploads dir with a server-generated (uuid) name, not original
    new_files = _files_in_uploads() - before
    assert len(new_files) == 1
    stored = new_files.pop()
    assert stored != filename
    assert len(stored.split(".")[0]) == 32  # uuid4 hex
    stored_path = os.path.join(get_settings().UPLOAD_DIR, stored)
    assert os.path.exists(stored_path)

    # Re-encoded: stored file is a valid, readable image (re-encoding may be
    # byte-identical for simple images, so we verify readability, not diff).
    with open(stored_path, "rb") as fh:
        stored_bytes = fh.read()
    Image.open(io.BytesIO(stored_bytes)).verify()

    # No private path leaked in the response
    assert stored not in resp.text
    assert get_settings().UPLOAD_DIR not in resp.text


# --------------------------------------------------------------------------- #
# Invalid uploads
# --------------------------------------------------------------------------- #
def test_unsupported_extension(client, db_session, valid_png):
    session = _make_session(db_session)
    before = _files_in_uploads()
    resp = _upload(client, session.id, "person", "bad.gif", valid_png, "image/png")
    assert resp.status_code == 400
    assert db_session.query(UploadedImage).count() == 0
    assert _files_in_uploads() == before


def test_mime_mismatch(client, db_session, valid_png):
    session = _make_session(db_session)
    before = _files_in_uploads()
    # PNG content declared as JPEG
    resp = _upload(client, session.id, "person", "x.png", valid_png, "image/jpeg")
    assert resp.status_code == 400
    assert db_session.query(UploadedImage).count() == 0
    assert _files_in_uploads() == before


def test_invalid_magic_bytes(client, db_session):
    session = _make_session(db_session)
    before = _files_in_uploads()
    # JPEG extension but PNG magic bytes
    resp = _upload(client, session.id, "person", "x.jpg", b"\x89PNG\r\n\x1a\nxxxx", "image/jpeg")
    assert resp.status_code == 400
    assert db_session.query(UploadedImage).count() == 0
    assert _files_in_uploads() == before


def test_corrupt_image(client, db_session, corrupt_image):
    session = _make_session(db_session)
    before = _files_in_uploads()
    resp = _upload(client, session.id, "person", "x.png", corrupt_image, "image/png")
    assert resp.status_code == 400
    assert db_session.query(UploadedImage).count() == 0
    assert _files_in_uploads() == before


def test_oversized_file_413(client, db_session, temp_storage):
    settings = get_settings()
    original = settings.MAX_FILE_SIZE_MB
    settings.MAX_FILE_SIZE_MB = 0.0001  # ~104 bytes
    try:
        session = _make_session(db_session)
        before = _files_in_uploads()
        big = b"\x89PNG\r\n\x1a\n" + b"0" * 4096
        resp = _upload(client, session.id, "person", "big.png", big, "image/png")
        assert resp.status_code == 413
        assert db_session.query(UploadedImage).count() == 0
        assert _files_in_uploads() == before
    finally:
        settings.MAX_FILE_SIZE_MB = original


def test_excessive_dimensions(client, db_session, oversized_image):
    session = _make_session(db_session)
    before = _files_in_uploads()
    resp = _upload(client, session.id, "person", "huge.png", oversized_image, "image/png")
    assert resp.status_code == 400
    assert db_session.query(UploadedImage).count() == 0
    assert _files_in_uploads() == before


def test_invalid_image_type(client, db_session, valid_png):
    session = _make_session(db_session)
    resp = _upload(client, session.id, "hat", "x.png", valid_png, "image/png")
    assert resp.status_code == 400
    assert db_session.query(UploadedImage).count() == 0


def test_nonexistent_session(client, valid_png):
    resp = _upload(client, uuid.uuid4(), "person", "x.png", valid_png, "image/png")
    assert resp.status_code == 404


def test_missing_fields(client):
    # No file / no form fields
    resp = client.post(ENDPOINT)
    assert resp.status_code == 422


# --------------------------------------------------------------------------- #
# Malware scanner behavior (mocked at the route's import location)
# --------------------------------------------------------------------------- #
def test_scanner_disabled_dev_noop(client, db_session, valid_png, monkeypatch):
    # CLAMAV_ENABLED=False -> documented no-op (scan_file returns True).
    session = _make_session(db_session)
    resp = _upload(client, session.id, "person", "x.png", valid_png, "image/png")
    assert resp.status_code == 201


def test_scanner_clean_true_succeeds(client, db_session, valid_png, monkeypatch):
    # scan_file -> True (clean): upload succeeds, record + file exist.
    monkeypatch.setattr("app.api.v1.images.scan_file", lambda _p: True)
    session = _make_session(db_session)
    before = _files_in_uploads()
    resp = _upload(client, session.id, "person", "x.png", valid_png, "image/png")
    assert resp.status_code == 201
    rec = db_session.query(UploadedImage).filter_by(id=uuid.UUID(resp.json()["id"])).one()
    assert rec.session_id == session.id
    new_files = _files_in_uploads() - before
    assert len(new_files) == 1
    assert os.path.exists(os.path.join(get_settings().UPLOAD_DIR, new_files.pop()))


def test_scanner_malware_false_rejected_and_cleanup(client, db_session, valid_png, monkeypatch):
    # scan_file -> False (malware detected): reject 400, no record, file removed.
    monkeypatch.setattr("app.api.v1.images.scan_file", lambda _p: False)
    session = _make_session(db_session)
    before = _files_in_uploads()
    resp = _upload(client, session.id, "person", "x.png", valid_png, "image/png")
    assert resp.status_code == 400
    assert db_session.query(UploadedImage).count() == 0
    assert _files_in_uploads() == before  # new file deleted, pre-existing intact


def test_scanner_unavailable_503_and_cleanup(client, db_session, valid_png, monkeypatch):
    def _boom(_path):
        raise MalwareScanUnavailableError("unavailable")

    monkeypatch.setattr("app.api.v1.images.scan_file", _boom)
    session = _make_session(db_session)
    before = _files_in_uploads()
    resp = _upload(client, session.id, "person", "x.png", valid_png, "image/png")
    assert resp.status_code == 503
    assert db_session.query(UploadedImage).count() == 0
    assert _files_in_uploads() == before  # stored file removed


# --------------------------------------------------------------------------- #
# Database failure & cleanup
# --------------------------------------------------------------------------- #
def test_db_commit_failure_preserves_exception_and_cleans(
    client, db_session, valid_png, monkeypatch
):
    session = _make_session(db_session)
    before = _files_in_uploads()
    calls = {"rollback": 0}

    def _commit():
        raise RuntimeError("commit boom")

    def _rollback():
        calls["rollback"] += 1

    monkeypatch.setattr(db_session, "commit", _commit)
    monkeypatch.setattr(db_session, "rollback", _rollback)

    with pytest.raises(RuntimeError, match="commit boom"):
        _upload(client, session.id, "person", "x.png", valid_png, "image/png")

    assert calls["rollback"] == 1  # rollback attempted
    # File created by this request removed; pre-existing files untouched.
    assert _files_in_uploads() == before
    # No committed record: the commit raised, so nothing was persisted. (We do
    # not assert an in-session count here because the stubbed rollback leaves a
    # pending object that autoflushes; the durable guarantee is no commit.)


def test_rollback_failure_does_not_mask_original(
    client, db_session, valid_png, monkeypatch
):
    session = _make_session(db_session)
    before = _files_in_uploads()

    def _commit():
        raise RuntimeError("commit boom")

    def _rollback():
        raise RuntimeError("rollback boom")

    monkeypatch.setattr(db_session, "commit", _commit)
    monkeypatch.setattr(db_session, "rollback", _rollback)

    with pytest.raises(RuntimeError, match="commit boom"):
        _upload(client, session.id, "person", "x.png", valid_png, "image/png")

    assert _files_in_uploads() == before


# --------------------------------------------------------------------------- #
# Security checks
# --------------------------------------------------------------------------- #
def test_original_filename_cannot_control_storage(client, db_session, valid_png):
    session = _make_session(db_session)
    before = _files_in_uploads()
    evil = "../../../../evil.png"
    resp = _upload(client, session.id, "person", evil, valid_png, "image/png")
    assert resp.status_code == 201
    new_files = _files_in_uploads() - before
    assert len(new_files) == 1
    # Stored file is a uuid inside uploads; traversal neutralized.
    assert "/" not in new_files.pop()
    assert "evil" not in resp.text


def test_private_storage_not_publicly_accessible(client):
    # No route should serve the uploads directory.
    paths = client.app.openapi()["paths"]
    assert not any("storage" in p or "uploads" in p for p in paths)
    resp = client.get("/storage/uploads/anything.png")
    assert resp.status_code == 404


def test_error_response_no_internal_details(client, db_session, corrupt_image):
    session = _make_session(db_session)
    resp = _upload(client, session.id, "person", "x.png", corrupt_image, "image/png")
    assert resp.status_code == 400
    body = resp.text.lower()
    assert get_settings().UPLOAD_DIR not in resp.text
    assert "traceback" not in body
    assert "sqlalchemy" not in body