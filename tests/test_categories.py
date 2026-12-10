from app.models.category import Category

ENDPOINT = "/api/v1/categories"


def _add_categories(db_session, names):
    for name in names:
        db_session.add(Category(name=name))
    db_session.flush()


def test_empty_returns_200_and_empty_list(client):
    resp = client.get(ENDPOINT)
    assert resp.status_code == 200
    assert resp.json() == []


def test_multiple_categories_returned(client, db_session):
    _add_categories(db_session, ["Shirts", "Pants", "Shoes"])
    resp = client.get(ENDPOINT)
    assert resp.status_code == 200
    names = [c["name"] for c in resp.json()]
    assert names == ["Shirts", "Pants", "Shoes"]


def test_ordered_by_id_ascending(client, db_session):
    _add_categories(db_session, ["First", "Second", "Third"])
    data = client.get(ENDPOINT).json()
    ids = [c["id"] for c in data]
    assert ids == sorted(ids)


def test_response_fields(client, db_session):
    _add_categories(db_session, ["FieldCheck"])
    item = client.get(ENDPOINT).json()[0]
    assert set(item.keys()) == {"id", "name", "created_at", "updated_at"}
    assert isinstance(item["id"], int)
    assert item["name"] == "FieldCheck"


def test_invalid_db_condition_no_internal_leak(client, db_session):
    # Drop the table to force a controlled error. In production (DEBUG=False)
    # the app must return a bare 500 without leaking SQL/paths/credentials.
    # (With DEBUG=True Starlette intentionally returns a traceback, so we build
    # the app in production mode for this check.)
    from fastapi.testclient import TestClient
    from app.core.config import get_settings
    from app.database.connection import get_db
    from app.main import create_application

    db_session.execute(__import__("sqlalchemy").text("DROP TABLE categories"))
    db_session.flush()

    settings = get_settings()
    original_debug = settings.DEBUG
    settings.DEBUG = False
    try:
        prod_app = create_application()
    finally:
        settings.DEBUG = original_debug

    def _override():
        yield db_session

    prod_app.dependency_overrides[get_db] = _override
    try:
        with TestClient(prod_app, raise_server_exceptions=False) as c:
            resp = c.get(ENDPOINT)
    finally:
        prod_app.dependency_overrides.pop(get_db, None)

    assert resp.status_code == 500
    body = resp.text.lower()
    assert "traceback" not in body
    assert "sqlalchemy" not in body
    assert "select" not in body
    assert "sqlite" not in body