import os
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_optional
from app.core.config import get_settings
from app.database.connection import get_db
from app.models.generated_result import GeneratedResult
from app.models.user import User
from app.services.session_service import authorize_session
from app.utils.file_utils import safe_join

router = APIRouter(prefix="/results", tags=["Results"])
settings = get_settings()

# Only these stored extensions are served, with explicit media types. The stored
# name is server-generated, but we still refuse anything unexpected.
_MEDIA_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}

_NOT_FOUND = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="result not found")


def _resolve_result_path(stored_name: str) -> str:
    """Resolve a stored filename to a real path confined to RESULTS_DIR.

    Rejects absolute paths, traversal, symlink escapes, and non-regular files by
    raising; callers translate any failure into a generic 404.
    """
    if not stored_name or os.path.isabs(stored_name):
        raise ValueError("invalid stored path")
    ext = os.path.splitext(stored_name)[1].lower().lstrip(".")
    if ext not in _MEDIA_TYPES:
        raise ValueError("unsupported extension")

    base = os.path.realpath(settings.RESULTS_DIR)
    joined = safe_join(base, stored_name)  # blocks .. and absolute paths
    real = os.path.realpath(joined)
    # The fully-resolved path must stay inside the resolved storage directory.
    if os.path.commonpath([base, real]) != base:
        raise ValueError("path escapes storage")
    if os.path.islink(joined):
        raise ValueError("symlink not allowed")
    if not os.path.isfile(real):
        raise ValueError("not a regular file")
    return real


@router.get("/{result_id}", status_code=status.HTTP_200_OK)
def get_result(
    result_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_guest_token: str | None = Header(default=None, alias="X-Guest-Token"),
) -> FileResponse:
    result = db.get(GeneratedResult, result_id)
    if result is None:
        raise _NOT_FOUND

    # Only completed results are served; pending/failed are never exposed.
    if result.status != "completed":
        raise _NOT_FOUND

    session = result.session
    # Ownership via the existing service; UUID alone never grants access.
    if session is None or not authorize_session(session, current_user, x_guest_token):
        raise _NOT_FOUND

    try:
        path = _resolve_result_path(result.result_path)
    except (ValueError, OSError):
        raise _NOT_FOUND

    ext = os.path.splitext(result.result_path)[1].lower().lstrip(".")
    return FileResponse(
        path,
        media_type=_MEDIA_TYPES[ext],
        filename=result.result_path,
        content_disposition_type="inline",
        headers={"Cache-Control": "private, no-store"},
    )