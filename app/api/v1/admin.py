import os

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin
from app.api.v1.images import _read_bounded
from app.core.config import get_settings
from app.database.connection import get_db
from app.models.product import Product
from app.models.product_image import ProductImage
from app.models.user import User
from app.schemas.product_image import ProductImageResponse
from app.services.image_service import ImageValidationError, process_and_store
from app.services.malware_scanner import MalwareScanUnavailableError, scan_file
from app.utils.file_utils import safe_join

router = APIRouter(prefix="/admin/products", tags=["Admin: Product Images"])
settings = get_settings()


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


@router.post(
    "/{product_id}/images",
    response_model=ProductImageResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_product_image(
    product_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _admin: User = Depends(get_current_admin),
) -> ProductImageResponse:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="product not found")

    data = _read_bounded(file)
    try:
        stored_name = process_and_store(
            data,
            file.filename or "",
            file.content_type,
            dest_dir=settings.PRODUCT_IMAGE_DIR,
        )
    except ImageValidationError as exc:
        raise HTTPException(status_code=400, detail="invalid image") from exc

    stored_path = safe_join(settings.PRODUCT_IMAGE_DIR, stored_name)

    try:
        is_clean = scan_file(stored_path)
    except MalwareScanUnavailableError as exc:
        _remove(stored_path)
        raise HTTPException(
            status_code=503, detail="malware scanning unavailable"
        ) from exc

    if not is_clean:
        _remove(stored_path)
        raise HTTPException(status_code=400, detail="file rejected by malware scan")

    record = ProductImage(product_id=product_id, image_path=stored_name)
    try:
        db.add(record)
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        _remove(stored_path)
        raise

    try:
        db.refresh(record)
    except Exception:
        pass

    return ProductImageResponse(
        id=record.id,
        product_id=record.product_id,
        image_url=f"/api/v1/products/{record.product_id}/images/{record.id}",
        created_at=record.created_at,
    )