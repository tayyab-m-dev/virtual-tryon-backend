import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class TryOnResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    result_url: str | None = None
    processing_time: Decimal | None = None
    status: str


class TryOnSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    created_at: datetime
    result: TryOnResultResponse | None = None
    error: str | None = None
    # Raw guest token, returned ONCE at guest session creation only. Never a hash.
    guest_token: str | None = None