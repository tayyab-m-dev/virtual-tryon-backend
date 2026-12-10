import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.database.connection import Base, get_db
import app.models  # noqa: F401  (register all models on Base.metadata)
from app.main import app  # imported last: rebinds `app` to the FastAPI instance


# --------------------------------------------------------------------------- #
# Database: isolated in-memory SQLite, never the production engine/DB.
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="function")
def test_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    # Enforce foreign keys on every connection (SQLite disables them by default).
    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    try:
        yield engine
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture(scope="function")
def db_session(test_engine):
    """Session bound to an outer transaction that endpoint commits cannot escape.

    join_transaction_mode="create_savepoint" makes each db.commit() inside a
    route release a savepoint, not the outer transaction, which is rolled back
    after the test.

    NOTE / LIMITATION: with StaticPool (single shared connection) a real
    ``session.commit()`` still escapes to the outer transaction in SQLite, so a
    *committed* row is NOT removed by ``outer.rollback()``. Reliable isolation
    therefore comes from the function-scoped engine (a fresh DB per test). The
    outer transaction is still useful to prove that commit() does not END it.
    For a rollback-removes-the-row proof, use ``session.flush()`` (not commit).
    """
    connection = test_engine.connect()
    transaction = connection.begin()
    session = sessionmaker(
        bind=connection, join_transaction_mode="create_savepoint"
    )()
    # Expose the outer transaction so tests can prove rollback isolation.
    session.info["outer_transaction"] = transaction
    try:
        yield session
    finally:
        # Each cleanup step is guarded so one failure cannot skip the rest.
        try:
            session.close()
        finally:
            try:
                transaction.rollback()
            finally:
                connection.close()


# --------------------------------------------------------------------------- #
# Storage: temporary directories; patch the shared cached Settings object that
# every module captured at import time (do NOT clear the lru_cache, or modules
# would keep the old object).
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="function")
def temp_storage(tmp_path):
    uploads = tmp_path / "uploads"
    results = tmp_path / "results"
    temp = tmp_path / "temp"
    for d in (uploads, results, temp):
        d.mkdir(parents=True, exist_ok=True)

    settings = get_settings()
    originals = {
        "UPLOAD_DIR": settings.UPLOAD_DIR,
        "RESULTS_DIR": settings.RESULTS_DIR,
        "TEMP_DIR": settings.TEMP_DIR,
    }
    settings.UPLOAD_DIR = str(uploads)
    settings.RESULTS_DIR = str(results)
    settings.TEMP_DIR = str(temp)
    try:
        yield {"uploads": uploads, "results": results, "temp": temp}
    finally:
        for key, val in originals.items():
            setattr(settings, key, val)


# --------------------------------------------------------------------------- #
# Application client with get_db overridden; overrides restored after each test.
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="function")
def client(db_session, temp_storage):
    def _override_get_db():
        yield db_session

    # Preserve any pre-existing override and restore it (or remove ours) on
    # teardown, so we never clobber an override a caller set up earlier.
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as c:
            yield c
    finally:
        if previous is not None:
            app.dependency_overrides[get_db] = previous
        else:
            app.dependency_overrides.pop(get_db, None)


# --------------------------------------------------------------------------- #
# Image factories.
# --------------------------------------------------------------------------- #
def _image_bytes(fmt: str, size=(64, 64), color=(120, 30, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture
def valid_png():
    return _image_bytes("PNG")


@pytest.fixture
def valid_jpeg():
    return _image_bytes("JPEG")


@pytest.fixture
def valid_webp():
    return _image_bytes("WEBP")


@pytest.fixture
def corrupt_image():
    return b"\x89PNG\r\n\x1a\nthis-is-not-a-real-png"


@pytest.fixture
def oversized_image():
    # 5000x5000 exceeds MAX_IMAGE_WIDTH/HEIGHT (4096) and pixel limit.
    return _image_bytes("PNG", size=(5000, 5000))