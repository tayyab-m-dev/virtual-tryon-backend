import io
import os
import uuid

import pytest
from PIL import Image

from app.core.config import get_settings
from app.models.generated_result import GeneratedResult
from app.models.tryon_session import TryOnSession
from app.models.uploaded_image import UploadedImage
from app.services.malware_scanner import MalwareScanUnavailableError
from app.services.session_service import hash_guest_token
from app.services.tryon_service import ProcessingOutcome

ENDPOINT = "/api/v1/tryon"


def _uploads():
    return set(os.listdir(get_settings().UPLOAD_DIR)) - {".gitkeep"}


def _results():
    return set(os.listdir(get_settings().RESULTS_DIR)) - {".gitkeep"}


def _post(client, person, clothing):
    files = {
        "person_image": ("person.png", person, "image/png"),
        "clothing_image": ("clothing.png", clothing, "image/png"),
    }
    return client.post(ENDPOINT, files=files)


def _post_valid(client, valid_png, valid_jpeg):
    # Correct content types per format.
    files = {
        "person_image": ("person.png", valid_png, "image/png"),
        "clothing_image": ("clothing.jpg", valid_jpeg, "image/jpeg"),
    }
    return client.post(ENDPOINT, files=files)


def _counts(db_session):
    return (
        db_session.query(TryOnSession).count(),
        db_session.query(UploadedImage).count(),
        db_session.query(GeneratedResult).count(),
    )


# --------------------------------------------------------------------------- #
# Successful request
# --------------------------------------------------------------------------- #
def test_valid_tryon_success(client, db_session, temp_storage, valid_png, valid_jpeg):
    before_up, before_res = _uploads(), _results()
    resp = _post_valid(client, valid_png, valid_jpeg)
    assert resp.status_code == 201
    body = resp.json()

    # Session fields + UUID (guest flow returns a one-time guest_token)
    assert set(body.keys()) == {
        "id",
        "status",
        "created_at",
        "result",
        "error",
        "guest_token",
    }
    assert isinstance(body["guest_token"], str) and body["guest_token"]
    session_id = uuid.UUID(body["id"])
    assert body["status"] == "completed"
    assert body["error"] is None

    # Result nested; completed result exposes a relative delivery URL.
    assert body["result"] is not None
    assert body["result"]["result_url"] == f"/api/v1/results/{body['result']['id']}"
    assert body["result"]["status"] == "completed"
    assert body["result"]["processing_time"] is not None

    # DB records
    assert db_session.query(TryOnSession).filter_by(id=session_id).one()
    uploads = db_session.query(UploadedImage).filter_by(session_id=session_id).all()
    assert len(uploads) == 2
    assert {u.image_type for u in uploads} == {"person", "clothing"}
    results = db_session.query(GeneratedResult).filter_by(session_id=session_id).all()
    assert len(results) == 1
    assert results[0].status == "completed"
    assert results[0].processing_time is not None

    # Files in temp storage
    new_up = _uploads() - before_up
    new_res = _results() - before_res
    assert len(new_up) == 2
    assert len(new_res) == 1

    # No private paths leaked
    assert get_settings().UPLOAD_DIR not in resp.text
    assert get_settings().RESULTS_DIR not in resp.text


# --------------------------------------------------------------------------- #
# Input validation
# --------------------------------------------------------------------------- #
def test_missing_person_image(client, db_session, valid_png):
    before = (_uploads(), _results())
    resp = client.post(
        ENDPOINT, files={"clothing_image": ("c.png", valid_png, "image/png")}
    )
    assert resp.status_code == 422
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before


def test_missing_clothing_image(client, db_session, valid_png):
    before = (_uploads(), _results())
    resp = client.post(
        ENDPOINT, files={"person_image": ("p.png", valid_png, "image/png")}
    )
    assert resp.status_code == 422
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before


def test_invalid_person_image(client, db_session, valid_png, corrupt_image):
    before = (_uploads(), _results())
    resp = _post(client, corrupt_image, valid_png)
    assert resp.status_code == 400
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before


def test_invalid_clothing_image(client, db_session, valid_png, corrupt_image):
    before = (_uploads(), _results())
    resp = _post(client, valid_png, corrupt_image)
    assert resp.status_code == 400
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before


def test_unsupported_extension(client, db_session, valid_png):
    before = (_uploads(), _results())
    resp = client.post(
        ENDPOINT,
        files={
            "person_image": ("p.gif", valid_png, "image/png"),
            "clothing_image": ("c.png", valid_png, "image/png"),
        },
    )
    assert resp.status_code == 400
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before


def test_mime_mismatch(client, db_session, valid_png):
    before = (_uploads(), _results())
    resp = client.post(
        ENDPOINT,
        files={
            "person_image": ("p.png", valid_png, "image/jpeg"),  # png as jpeg
            "clothing_image": ("c.png", valid_png, "image/png"),
        },
    )
    assert resp.status_code == 400
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before


def test_oversized_person_image(client, db_session, temp_storage, valid_png):
    settings = get_settings()
    original = settings.MAX_FILE_SIZE_MB
    settings.MAX_FILE_SIZE_MB = 0.0001
    try:
        before = (_uploads(), _results())
        big = b"\x89PNG\r\n\x1a\n" + b"0" * 4096
        resp = _post(client, big, valid_png)
        assert resp.status_code == 413
        assert _counts(db_session) == (0, 0, 0)
        assert (_uploads(), _results()) == before
    finally:
        settings.MAX_FILE_SIZE_MB = original


def test_oversized_clothing_image(client, db_session, temp_storage, valid_png):
    settings = get_settings()
    original = settings.MAX_FILE_SIZE_MB
    settings.MAX_FILE_SIZE_MB = 0.0001
    try:
        before = (_uploads(), _results())
        big = b"\x89PNG\r\n\x1a\n" + b"0" * 4096
        resp = _post(client, valid_png, big)
        assert resp.status_code == 413
        assert _counts(db_session) == (0, 0, 0)
        assert (_uploads(), _results()) == before
    finally:
        settings.MAX_FILE_SIZE_MB = original


# --------------------------------------------------------------------------- #
# Malware scanner (mocked at app.api.v1.tryon.scan_file)
# --------------------------------------------------------------------------- #
def test_scanner_disabled_succeeds(client, db_session, valid_png, monkeypatch):
    monkeypatch.setattr("app.api.v1.tryon.scan_file", lambda _p: True)
    before = (_uploads(), _results())
    resp = _post(client, valid_png, valid_png)
    assert resp.status_code == 201
    assert _counts(db_session) == (1, 2, 1)
    assert len(_uploads() - before[0]) == 2
    assert len(_results() - before[1]) == 1


def test_scanner_unavailable_503_and_cleanup(client, db_session, valid_png, monkeypatch):
    def _boom(_p):
        raise MalwareScanUnavailableError("unavailable")

    monkeypatch.setattr("app.api.v1.tryon.scan_file", _boom)
    called = {"n": 0}
    monkeypatch.setattr(
        "app.api.v1.tryon.get_processor",
        lambda: type("P", (), {"process": lambda *a, **k: called.__setitem__("n", called["n"] + 1)})(),
    )
    before = (_uploads(), _results())
    resp = _post(client, valid_png, valid_png)
    assert resp.status_code == 503
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before
    assert called["n"] == 0  # processor never called


def test_scanner_person_malware_rejected(client, db_session, valid_png, monkeypatch):
    # scan_file returns False for the person image (first call), True otherwise.
    calls = {"n": 0}

    def _scan(_p):
        calls["n"] += 1
        return calls["n"] != 1  # first (person) -> False

    monkeypatch.setattr("app.api.v1.tryon.scan_file", _scan)
    called = {"n": 0}
    monkeypatch.setattr(
        "app.api.v1.tryon.get_processor",
        lambda: type("P", (), {"process": lambda *a, **k: called.__setitem__("n", called["n"] + 1)})(),
    )
    before = (_uploads(), _results())
    resp = _post(client, valid_png, valid_png)
    assert resp.status_code == 400
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before
    assert called["n"] == 0  # processor never called


def test_scanner_clothing_malware_rejected(client, db_session, valid_png, monkeypatch):
    # Person scan True (1st call), clothing scan False (2nd call).
    calls = {"n": 0}

    def _scan(_p):
        calls["n"] += 1
        return calls["n"] == 1  # only the first (person) is clean

    monkeypatch.setattr("app.api.v1.tryon.scan_file", _scan)
    called = {"n": 0}
    monkeypatch.setattr(
        "app.api.v1.tryon.get_processor",
        lambda: type("P", (), {"process": lambda *a, **k: called.__setitem__("n", called["n"] + 1)})(),
    )
    before = (_uploads(), _results())
    resp = _post(client, valid_png, valid_png)
    assert resp.status_code == 400
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before
    assert called["n"] == 0  # processor never called


# --------------------------------------------------------------------------- #
# Processor behavior (mocked at app.api.v1.tryon.get_processor)
# --------------------------------------------------------------------------- #
class _CompletedProcessor:
    def process(self, session_id, person_path, clothing_path, track=None):
        name = f"{uuid.uuid4().hex}.png"
        target = os.path.join(get_settings().RESULTS_DIR, name)
        with open(target, "wb") as fh:
            fh.write(b"result")
        if track:
            track(target)
        return ProcessingOutcome(status="completed", result_path=name, processing_time=None)


def test_processor_completed(client, db_session, valid_png, monkeypatch):
    monkeypatch.setattr("app.api.v1.tryon.get_processor", lambda: _CompletedProcessor())
    resp = _post(client, valid_png, valid_png)
    assert resp.status_code == 201
    assert resp.json()["status"] == "completed"
    assert _counts(db_session) == (1, 2, 1)


class _RaisesBeforeResult:
    def process(self, session_id, person_path, clothing_path, track=None):
        raise RuntimeError("processor boom")


def test_processor_raises_before_result(client, db_session, valid_png, monkeypatch):
    monkeypatch.setattr("app.api.v1.tryon.get_processor", lambda: _RaisesBeforeResult())
    before = (_uploads(), _results())
    with pytest.raises(RuntimeError, match="processor boom"):
        _post(client, valid_png, valid_png)
    assert _counts(db_session) == (0, 0, 0)
    assert (_uploads(), _results()) == before  # input files cleaned


class _CreatesThenRaises:
    def process(self, session_id, person_path, clothing_path, track=None):
        name = f"{uuid.uuid4().hex}.png"
        target = os.path.join(get_settings().RESULTS_DIR, name)
        with open(target, "wb") as fh:
            fh.write(b"partial")
        if track:
            track(target)
        raise RuntimeError("processor boom after file")


def test_processor_creates_file_then_raises(client, db_session, valid_png, monkeypatch):
    monkeypatch.setattr("app.api.v1.tryon.get_processor", lambda: _CreatesThenRaises())
    before = (_uploads(), _results())
    with pytest.raises(RuntimeError, match="processor boom after file"):
        _post(client, valid_png, valid_png)
    assert _counts(db_session) == (0, 0, 0)
    # Both input files and the partial result file cleaned.
    assert (_uploads(), _results()) == before


class _FailedProcessor:
    def process(self, session_id, person_path, clothing_path, track=None):
        name = f"{uuid.uuid4().hex}.png"
        target = os.path.join(get_settings().RESULTS_DIR, name)
        with open(target, "wb") as fh:
            fh.write(b"r")
        if track:
            track(target)
        return ProcessingOutcome(status="failed", result_path=name, processing_time=None, error="mock fail")


def test_processor_failed_outcome(client, db_session, valid_png, monkeypatch):
    # Documented behavior: the route stores whatever the processor returns.
    monkeypatch.setattr("app.api.v1.tryon.get_processor", lambda: _FailedProcessor())
    resp = _post(client, valid_png, valid_png)
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "failed"
    assert body["error"] == "mock fail"
    assert body["result"]["status"] == "failed"


# --------------------------------------------------------------------------- #
# Database failure & cleanup
# --------------------------------------------------------------------------- #
def test_db_commit_failure_preserves_exception_and_cleans(
    client, db_session, valid_png, monkeypatch
):
    before = (_uploads(), _results())
    calls = {"rollback": 0}

    def _commit():
        raise RuntimeError("commit boom")

    def _rollback():
        calls["rollback"] += 1

    monkeypatch.setattr(db_session, "commit", _commit)
    monkeypatch.setattr(db_session, "rollback", _rollback)

    with pytest.raises(RuntimeError, match="commit boom"):
        _post(client, valid_png, valid_png)

    assert calls["rollback"] == 1
    assert (_uploads(), _results()) == before  # input + result files removed


def test_rollback_failure_does_not_mask_original(client, db_session, valid_png, monkeypatch):
    before = (_uploads(), _results())

    def _commit():
        raise RuntimeError("commit boom")

    def _rollback():
        raise RuntimeError("rollback boom")

    monkeypatch.setattr(db_session, "commit", _commit)
    monkeypatch.setattr(db_session, "rollback", _rollback)

    with pytest.raises(RuntimeError, match="commit boom"):
        _post(client, valid_png, valid_png)
    assert (_uploads(), _results()) == before


def test_post_commit_response_failure_keeps_records_and_files(
    client, db_session, valid_png, monkeypatch
):
    # Simulate a response-construction failure AFTER commit; committed records and
    # files must remain (no cleanup once committed).
    import app.api.v1.tryon as tryon_mod

    class _BoomResponse:
        def __init__(self, *a, **k):
            raise RuntimeError("response boom")

    monkeypatch.setattr(tryon_mod, "TryOnSessionResponse", _BoomResponse)
    before = (_uploads(), _results())
    with pytest.raises(RuntimeError, match="response boom"):
        _post(client, valid_png, valid_png)

    # Committed: records + files remain.
    assert _counts(db_session) == (1, 2, 1)
    assert len(_uploads() - before[0]) == 2
    assert len(_results() - before[1]) == 1


# --------------------------------------------------------------------------- #
# Security & privacy
# --------------------------------------------------------------------------- #
def test_original_filename_cannot_control_storage(client, db_session, valid_png):
    before = _uploads()
    resp = client.post(
        ENDPOINT,
        files={
            "person_image": ("../../../../evil.png", valid_png, "image/png"),
            "clothing_image": ("c.png", valid_png, "image/png"),
        },
    )
    assert resp.status_code == 201
    new_files = _uploads() - before
    assert len(new_files) == 2
    assert all("/" not in f for f in new_files)  # no traversal in stored names
    assert "evil" not in resp.text


def test_no_private_paths_or_secrets_in_errors(client, db_session, corrupt_image, valid_png):
    resp = _post(client, corrupt_image, valid_png)
    assert resp.status_code == 400
    assert get_settings().UPLOAD_DIR not in resp.text
    assert get_settings().RESULTS_DIR not in resp.text
    assert "traceback" not in resp.text.lower()


def test_storage_not_publicly_accessible(client):
    paths = client.app.openapi()["paths"]
    # The physical storage directory must never be mounted/exposed as a route.
    assert not any("storage" in p for p in paths)
    assert client.get("/storage/results/x.png").status_code == 404
    assert client.get("/storage/uploads/x.png").status_code == 404


# --------------------------------------------------------------------------- #
# Session retrieval result_url (GET /tryon/{id})
# --------------------------------------------------------------------------- #
def _register_login(client, username, email, password="password123"):
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    tok = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return tok.json()["access_token"]


def _get_session(client, session_id, token=None, guest_token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if guest_token is not None:
        headers["X-Guest-Token"] = guest_token
    return client.get(f"{ENDPOINT}/{session_id}", headers=headers)


def test_retrieval_completed_result_has_correct_url(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    created = _post_valid(client, valid_png, valid_jpeg).json()
    sid = created["id"]
    rid = created["result"]["id"]

    resp = _get_session(client, sid, guest_token=created["guest_token"])
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["result_url"] == f"/api/v1/results/{rid}"
    assert body["guest_token"] is None  # never re-issued


def test_retrieval_without_result_has_null_url(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    created = _post_valid(client, valid_png, valid_jpeg).json()
    sid = created["id"]
    # Remove the generated result so the session has no completed result.
    db_session.query(GeneratedResult).filter_by(session_id=uuid.UUID(sid)).delete()
    db_session.flush()

    resp = _get_session(client, sid, guest_token=created["guest_token"])
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"] is None
    assert "result_url" not in body  # no result object -> no nested url


def test_retrieval_failed_result_has_null_url(client, db_session, temp_storage):
    token = "guest-token-retrieval-failed"
    s = TryOnSession(user_id=None, status="failed", guest_token_hash=hash_guest_token(token))
    db_session.add(s)
    db_session.flush()
    db_session.add(
        GeneratedResult(session_id=s.id, result_path="x.png", status="failed")
    )
    db_session.flush()

    resp = _get_session(client, s.id, guest_token=token)
    assert resp.status_code == 200
    result = resp.json()["result"]
    assert result["status"] == "failed"
    assert result["result_url"] is None


def test_guest_retrieval_no_token_or_path_leak(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    created = _post_valid(client, valid_png, valid_jpeg).json()
    resp = _get_session(client, created["id"], guest_token=created["guest_token"])
    text = resp.text
    assert created["guest_token"] not in text
    assert "guest_token_hash" not in text
    assert get_settings().RESULTS_DIR not in text
    assert get_settings().UPLOAD_DIR not in text


def test_registered_retrieval_correct_url_no_storage_info(
    client, db_session, temp_storage, valid_png, valid_jpeg
):
    token = _register_login(client, "alice", "alice@example.com")
    files = {
        "person_image": ("p.png", valid_png, "image/png"),
        "clothing_image": ("c.jpg", valid_jpeg, "image/jpeg"),
    }
    created = client.post(ENDPOINT, files=files, headers={"Authorization": f"Bearer {token}"}).json()
    rid = created["result"]["id"]

    resp = _get_session(client, created["id"], token=token)
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["result_url"] == f"/api/v1/results/{rid}"
    assert body["guest_token"] is None
    assert get_settings().RESULTS_DIR not in resp.text
    assert get_settings().UPLOAD_DIR not in resp.text