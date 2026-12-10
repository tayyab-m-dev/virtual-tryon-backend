from datetime import datetime

from pydantic import BaseModel


class ProductImageResponse(BaseModel):
    id: int
    product_id: int
    image_url: str
    created_at: datetime