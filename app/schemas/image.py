import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class UploadedImageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    image_type: str
    status: str = "uploaded"
    created_at: datetime