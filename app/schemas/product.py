from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ProductResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    category_id: int
    price: Decimal
    created_at: datetime
    updated_at: datetime
    images: list[str]
    primary_image_url: str | None


class ProductListResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    items: list[ProductResponse]
    total: int
    page: int
    page_size: int
    total_pages: int