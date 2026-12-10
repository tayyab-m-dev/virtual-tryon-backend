from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.database.connection import get_db
from app.models.product import Product
from app.schemas.product import ProductListResponse, ProductResponse

router = APIRouter(prefix="/products", tags=["Products"])


def _image_urls(product: Product) -> list[str]:
    # Deterministic order by ascending image id.
    ordered = sorted(product.images, key=lambda img: img.id)
    return [
        f"/api/v1/products/{product.id}/images/{img.id}" for img in ordered
    ]


def _to_response(product: Product) -> ProductResponse:
    urls = _image_urls(product)
    return ProductResponse(
        id=product.id,
        name=product.name,
        description=product.description,
        category_id=product.category_id,
        price=product.price,
        created_at=product.created_at,
        updated_at=product.updated_at,
        images=urls,
        primary_image_url=urls[0] if urls else None,
    )


@router.get("", response_model=ProductListResponse)
def list_products(
    category_id: int | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> ProductListResponse:
    filters = []
    if category_id is not None:
        filters.append(Product.category_id == category_id)

    total = db.scalar(
        select(func.count()).select_from(Product).where(*filters)
    ) or 0

    total_pages = (total + page_size - 1) // page_size if total > 0 else 0

    items = db.scalars(
        select(Product)
        .options(selectinload(Product.images))
        .where(*filters)
        .order_by(Product.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return ProductListResponse(
        items=[_to_response(p) for p in items],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.get("/{product_id}", response_model=ProductResponse, status_code=status.HTTP_200_OK)
def get_product(
    product_id: int,
    db: Session = Depends(get_db),
) -> ProductResponse:
    product = db.scalar(
        select(Product)
        .options(selectinload(Product.images))
        .where(Product.id == product_id)
    )
    if product is None:
        raise HTTPException(status_code=404, detail="product not found")
    return _to_response(product)