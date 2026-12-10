import os
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_optional
from app.core.config import get_settings
from app.database.connection import get_db
from app.models.tryon_session import TryOnSession
from app.models.uploaded_image import UploadedImage
from app.models.user import User
from app.schemas.image import UploadedImageResponse
from app.services.image_service import ImageValidationError, process_and_store
from app.services.malware_scanner import (
    MalwareScanUnavailableError,
    scan_file,
)
from app.services.session_service import authorize_session
from app.utils.file_utils import safe_join

router = APIRouter(prefix="/images", tags=["Images"])
settings = get_settings()

_ALLOWED_IMAGE_TYPES = {"person", "clothing"}
_CHUNK_SIZE = 1024 * 1024  # 1 MiB


def _read_bounded(file: UploadFile) -> bytes:
    """Read the upload in chunks, aborting as soon as the size limit is exceeded."""
    chunks: list[bytes] = []
    total = 0
    limit = settings.max_file_size_bytes
    try:
        while True:
            chunk = file.file.read(_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="file too large",
                )
            chunks.append(chunk)
    finally:
        file.file.close()
    return b"".join(chunks)


@router.post("/upload", response_model=UploadedImageResponse, status_code=status.HTTP_201_CREATED)
def upload_image(
    session_id: uuid.UUID = Form(...),
    image_type: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_guest_token: str | None = Header(default=None, alias="X-Guest-Token"),
) -> UploadedImage:
    if image_type not in _ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="image_type must be 'person' or 'clothing'")

    session = db.scalar(select(TryOnSession).where(TryOnSession.id == session_id))
    # Authorize BEFORE any file or DB write. Unauthorized and nonexistent sessions
    # both return 404 to avoid session enumeration. The UUID alone is never enough.
    if session is None or not authorize_session(session, current_user, x_guest_token):
        raise HTTPException(status_code=404, detail="session not found")

    data = _read_bounded(file)
    try:
        stored_name = process_and_store(data, file.filename or "", file.content_type)
    except ImageValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    stored_path = safe_join(settings.UPLOAD_DIR, stored_name)

    try:
        is_clean = scan_file(stored_path)
    except MalwareScanUnavailableError as exc:
        # Fail closed: remove the just-stored file and reject.
        try:
            os.remove(stored_path)
        except OSError:
            pass
        raise HTTPException(status_code=503, detail="malware scanning unavailable") from exc

    if not is_clean:
        # Scanner reported malware: remove the just-stored file and reject.
        try:
            os.remove(stored_path)
        except OSError:
            pass
        raise HTTPException(status_code=400, detail="file rejected by malware scan")

    record = UploadedImage(
        session_id=session_id,
        image_type=image_type,
        image_path=stored_name,
    )
    try:
        db.add(record)
        db.commit()
    except Exception:
        # Persistence failed BEFORE a successful commit: roll back (guarding
        # against a rollback error masking the original) and remove the orphaned
        # file created by this request only.
        try:
            db.rollback()
        except Exception:
            pass
        try:
            os.remove(stored_path)
        except OSError:
            pass
        raise
    # Commit succeeded: the row is durable. A refresh failure must NOT delete the
    # now-persisted file, so refresh is handled separately and never triggers
    # file cleanup.
    try:
        db.refresh(record)
    except Exception:
        pass
    return record