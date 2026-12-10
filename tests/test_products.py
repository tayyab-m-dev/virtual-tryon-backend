from decimal import Decimal

from sqlalchemy import event

from app.models.category import Category
from app.models.product import Product
from app.models.product_image import ProductImage

ENDPOINT = "/api/v1/products"


def _seed(db_session, n_products=0, category_name="Cat"):
    cat = Category(name=category_name)
    db_session.add(cat)
    db_session.flush()
    for i in range(n_products):
        db_session.add(
            Product(
                name=f"Product {i}",
                description=f"desc {i}",
                category_id=cat.id,
                price=Decimal("19.99"),
            )
        )
    db_session.flush()
    return cat


def test_empty_returns_200(client):
    resp = client.get(ENDPOINT)
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["total"] == 0
    assert body["total_pages"] == 0


def test_multiple_products_returned(client, db_session):
    _seed(db_session, n_products=3)
    body = client.get(ENDPOINT).json()
    assert body["total"] == 3
    assert len(body["items"]) == 3


def test_category_filter(client, db_session):
    cat = _seed(db_session, n_products=2, category_name="A")
    other = Category(name="B")
    db_session.add(other)
    db_session.flush()
    db_session.add(
        Product(name="Other", description=None, category_id=other.id, price=Decimal("5.00"))
    )
    db_session.flush()

    body = client.get(ENDPOINT, params={"category_id": cat.id}).json()
    assert body["total"] == 2
    assert all(item["category_id"] == cat.id for item in body["items"])


def test_pagination_multiple_pages(client, db_session):
    _seed(db_session, n_products=5)
    p1 = client.get(ENDPOINT, params={"page": 1, "page_size": 2}).json()
    p2 = client.get(ENDPOINT, params={"page": 2, "page_size": 2}).json()
    p3 = client.get(ENDPOINT, params={"page": 3, "page_size": 2}).json()
    assert len(p1["items"]) == 2
    assert len(p2["items"]) == 2
    assert len(p3["items"]) == 1
    # No overlap across pages (ordered by id asc).
    ids = [i["id"] for i in p1["items"] + p2["items"] + p3["items"]]
    assert len(ids) == len(set(ids)) == 5


def test_total_pages_calculation(client, db_session):
    _seed(db_session, n_products=5)
    body = client.get(ENDPOINT, params={"page_size": 2}).json()
    assert body["total"] == 5
    assert body["total_pages"] == 3  # ceil(5/2)


def test_default_pagination_values(client, db_session):
    _seed(db_session, n_products=3)
    body = client.get(ENDPOINT).json()
    assert body["page"] == 1
    assert body["page_size"] == 20


def test_page_zero_rejected(client):
    resp = client.get(ENDPOINT, params={"page": 0})
    assert resp.status_code == 422


def test_page_size_zero_rejected(client):
    resp = client.get(ENDPOINT, params={"page_size": 0})
    assert resp.status_code == 422


def test_page_size_over_max_rejected(client):
    resp = client.get(ENDPOINT, params={"page_size": 101})
    assert resp.status_code == 422


def test_decimal_price_preserved(client, db_session):
    cat = Category(name="PriceCat")
    db_session.add(cat)
    db_session.flush()
    db_session.add(
        Product(name="P", description=None, category_id=cat.id, price=Decimal("59.99"))
    )
    db_session.flush()
    item = client.get(ENDPOINT).json()["items"][0]
    # JSON has no Decimal; serialized as a number/string that equals 59.99.
    assert Decimal(str(item["price"])) == Decimal("59.99")


def test_response_fields(client, db_session):
    _seed(db_session, n_products=1)
    item = client.get(ENDPOINT).json()["items"][0]
    assert set(item.keys()) == {
        "id",
        "name",
        "description",
        "category_id",
        "price",
        "created_at",
        "updated_at",
        "images",
        "primary_image_url",
    }
    assert item["images"] == []
    assert item["primary_image_url"] is None


# --------------------------------------------------------------------------- #
# Image integration (Phase E.6)
# --------------------------------------------------------------------------- #
def _add_images(db_session, product, count):
    for _ in range(count):
        db_session.add(ProductImage(product_id=product.id, image_path="x.png"))
    db_session.flush()


def test_product_with_one_image(client, db_session):
    cat = _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    _add_images(db_session, product, 1)
    item = client.get(ENDPOINT).json()["items"][0]
    assert item["images"] == [f"/api/v1/products/{product.id}/images/{product.images[0].id}"]
    assert item["primary_image_url"] == item["images"][0]


def test_product_with_multiple_images_ordered(client, db_session):
    _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    _add_images(db_session, product, 3)
    item = client.get(ENDPOINT).json()["items"][0]
    ids = sorted(img.id for img in product.images)
    expected = [f"/api/v1/products/{product.id}/images/{i}" for i in ids]
    assert item["images"] == expected
    assert item["primary_image_url"] == expected[0]  # first by ascending id


def test_product_without_images(client, db_session):
    _seed(db_session, n_products=1)
    item = client.get(ENDPOINT).json()["items"][0]
    assert item["images"] == []
    assert item["primary_image_url"] is None


def test_multiple_products_different_images(client, db_session):
    _seed(db_session, n_products=2)
    products = db_session.query(Product).order_by(Product.id).all()
    _add_images(db_session, products[0], 1)
    _add_images(db_session, products[1], 2)
    items = client.get(ENDPOINT).json()["items"]
    assert len(items[0]["images"]) == 1
    assert len(items[1]["images"]) == 2
    assert items[0]["primary_image_url"] != items[1]["primary_image_url"]


def test_images_do_not_break_pagination(client, db_session):
    _seed(db_session, n_products=3)
    for p in db_session.query(Product).all():
        _add_images(db_session, p, 1)
    body = client.get(f"{ENDPOINT}?page=1&page_size=2").json()
    assert body["total"] == 3
    assert len(body["items"]) == 2
    assert all(item["images"] for item in body["items"])


def test_no_n_plus_one_query(client, db_session, test_engine):
    _seed(db_session, n_products=5)
    for p in db_session.query(Product).all():
        _add_images(db_session, p, 2)

    count = {"n": 0}

    def _before(conn, cursor, statement, parameters, context, executemany):
        if "product_images" in statement.lower():
            count["n"] += 1

    event.listen(test_engine, "before_cursor_execute", _before)
    try:
        resp = client.get(ENDPOINT)
        assert resp.status_code == 200
    finally:
        event.remove(test_engine, "before_cursor_execute", _before)

    # selectinload batches images in a single query, not one per product.
    assert count["n"] == 1


# --------------------------------------------------------------------------- #
# Product detail (Phase E.7)
# --------------------------------------------------------------------------- #
def test_detail_existing_product(client, db_session):
    _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    resp = client.get(f"{ENDPOINT}/{product.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == product.id
    assert body["name"] == product.name
    assert body["category_id"] == product.category_id
    assert set(body.keys()) == {
        "id", "name", "description", "category_id", "price",
        "created_at", "updated_at", "images", "primary_image_url",
    }


def test_detail_one_image(client, db_session):
    _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    _add_images(db_session, product, 1)
    body = client.get(f"{ENDPOINT}/{product.id}").json()
    assert body["images"] == [f"/api/v1/products/{product.id}/images/{product.images[0].id}"]
    assert body["primary_image_url"] == body["images"][0]


def test_detail_multiple_images_ordered(client, db_session):
    _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    _add_images(db_session, product, 3)
    body = client.get(f"{ENDPOINT}/{product.id}").json()
    ids = sorted(img.id for img in product.images)
    expected = [f"/api/v1/products/{product.id}/images/{i}" for i in ids]
    assert body["images"] == expected
    assert body["primary_image_url"] == expected[0]


def test_detail_without_images(client, db_session):
    _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    body = client.get(f"{ENDPOINT}/{product.id}").json()
    assert body["images"] == []
    assert body["primary_image_url"] is None


def test_detail_nonexistent_404(client):
    assert client.get(f"{ENDPOINT}/999999").status_code == 404


def test_detail_same_schema_as_listing(client, db_session):
    _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    _add_images(db_session, product, 1)
    listing_item = client.get(ENDPOINT).json()["items"][0]
    detail = client.get(f"{ENDPOINT}/{product.id}").json()
    assert set(detail.keys()) == set(listing_item.keys())


def test_detail_no_n_plus_one(client, db_session, test_engine):
    _seed(db_session, n_products=1)
    product = db_session.query(Product).one()
    _add_images(db_session, product, 4)

    count = {"n": 0}

    def _before(conn, cursor, statement, parameters, context, executemany):
        if "product_images" in statement.lower():
            count["n"] += 1

    event.listen(test_engine, "before_cursor_execute", _before)
    try:
        assert client.get(f"{ENDPOINT}/{product.id}").status_code == 200
    finally:
        event.remove(test_engine, "before_cursor_execute", _before)
    assert count["n"] == 1