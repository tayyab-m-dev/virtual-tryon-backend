from sqlalchemy import text

from app.database.connection import engine as prod_engine
from app.models.category import Category


def test_db_is_separate_from_dev(client, db_session):
    # Test session is in-memory SQLite; the dev engine is PostgreSQL.
    assert db_session.bind.dialect.name == "sqlite"
    assert prod_engine.dialect.name == "postgresql"
    assert db_session.bind is not prod_engine


def test_endpoint_commit_does_not_end_outer_transaction(client, db_session):
    # A route-style commit() must NOT commit the outer test transaction; it only
    # releases a savepoint, leaving the outer transaction active for rollback.
    conn = db_session.connection()
    assert conn.in_transaction()
    db_session.add(Category(name="probe"))
    db_session.commit()
    assert conn.in_transaction()  # outer transaction still open -> isolation holds
    db_session.rollback()  # clean up within this test


def test_rollback_removes_uncommitted_row(client, db_session, test_engine):
    """Reliable rollback proof using flush (not commit).

    A flushed (uncommitted) row lives inside the outer transaction. Rolling the
    outer transaction back removes it. Verified through the SAME connection (no
    second session sharing the StaticPool connection while the txn is open).
    """
    from sqlalchemy.orm import sessionmaker

    db_session.add(Category(name="flush_probe"))
    db_session.flush()  # visible in the transaction, NOT committed
    assert db_session.query(Category).count() == 1

    outer = db_session.info["outer_transaction"]
    assert outer.is_active
    outer.rollback()

    # Verify on the same connection after rollback (no concurrent second session).
    count = db_session.connection().execute(
        text("SELECT COUNT(*) FROM categories")
    ).scalar()
    assert count == 0


def test_committed_row_survives_outer_rollback_limitation(client, db_session):
    """Documents the StaticPool limitation: a real commit() escapes the savepoint.

    This is NOT a failure of isolation (the function-scoped engine still gives a
    fresh DB per test); it records the known behavior so we never claim a
    committed row is removed by outer.rollback().
    """
    db_session.add(Category(name="commit_probe"))
    db_session.commit()
    outer = db_session.info["outer_transaction"]
    outer.rollback()
    count = db_session.connection().execute(
        text("SELECT COUNT(*) FROM categories")
    ).scalar()
    assert count == 1  # committed row persists -> documented limitation


def test_engine_is_function_scoped_fresh_db(client, db_session):
    # Each test gets its own engine (function-scoped) -> a clean, isolated DB.
    assert db_session.query(Category).count() == 0


def test_temp_storage_used(client, temp_storage):
    from app.core.config import get_settings
    assert temp_storage["uploads"].exists()
    assert get_settings().UPLOAD_DIR == str(temp_storage["uploads"])
    assert get_settings().RESULTS_DIR == str(temp_storage["results"])


def test_dependency_override_present_during_test(client):
    from app.database.connection import get_db
    assert get_db in client.app.dependency_overrides


def test_override_removed_after_fixture():
    from app.database.connection import get_db
    from app.main import app
    # Runs without the client fixture -> no override should remain.
    assert get_db not in app.dependency_overrides