import os
import re

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.connection import get_db
from app.models.product_image import ProductImage
from app.utils.file_utils import safe_join

router = APIRouter(prefix="/products", tags=["Product Images"])
settings = get_settings()

_MEDIA_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}

# Server-generated names are uuid4 hex + an allowed extension.
_STORED_NAME_RE = re.compile(r"^[0-9a-f]{32}\.(jpg|jpeg|png|webp)$")

_NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="image not found")


def _resolve_product_image_path(stored_name: str) -> tuple[str, str]:
    """Resolve a stored filename to a real path confined to PRODUCT_IMAGE_DIR.

    Returns (real_path, media_type). Raises ValueError on any unsafe/invalid case;
    callers translate failures into a generic 404.
    """
    if not stored_name or os.path.isabs(stored_name):
        raise ValueError("invalid stored path")
    if not _STORED_NAME_RE.match(stored_name):
        raise ValueError("invalid stored filename")
    ext = stored_name.rsplit(".", 1)[1].lower()
    if ext not in _MEDIA_TYPES:
        raise ValueError("unsupported extension")

    base = os.path.realpath(settings.PRODUCT_IMAGE_DIR)
    joined = safe_join(base, stored_name)  # blocks .. and absolute paths
    real = os.path.realpath(joined)
    if os.path.commonpath([base, real]) != base:
        raise ValueError("path escapes storage")
    if os.path.islink(joined):
        raise ValueError("symlink not allowed")
    if not os.path.isfile(real):
        raise ValueError("not a regular file")
    return real, _MEDIA_TYPES[ext]


@router.get("/{product_id}/images/{image_id}", status_code=status.HTTP_200_OK)
def get_product_image(
    product_id: int,
    image_id: int,
    db: Session = Depends(get_db),
) -> FileResponse:
    record = db.get(ProductImage, image_id)
    if record is None or record.product_id != product_id:
        raise _NOT_FOUND

    try:
        path, media_type = _resolve_product_image_path(record.image_path)
    except (ValueError, OSError):
        raise _NOT_FOUND

    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Content-Disposition": "inline",
            "Cache-Control": "public, max-age=31536000, immutable",
        },
    )