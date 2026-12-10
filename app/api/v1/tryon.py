import os
import uuid

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_optional
from app.api.v1.images import _read_bounded
from app.core.config import get_settings
from app.database.connection import get_db
from app.models.generated_result import GeneratedResult
from app.models.tryon_session import TryOnSession
from app.models.uploaded_image import UploadedImage
from app.models.user import User
from app.schemas.tryon import TryOnResultResponse, TryOnSessionResponse
from app.services.image_service import ImageValidationError, process_and_store
from app.services.malware_scanner import MalwareScanUnavailableError, scan_file
from app.services.session_service import (
    authorize_session,
    generate_guest_token,
    hash_guest_token,
)
from app.services.tryon_service import get_processor
from app.utils.file_utils import safe_join

router = APIRouter(prefix="/tryon", tags=["Try-On"])
settings = get_settings()


def _cleanup_files(paths: list[str]) -> None:
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


@router.post("", response_model=TryOnSessionResponse, status_code=status.HTTP_201_CREATED)
def create_tryon(
    person_image: UploadFile = File(...),
    clothing_image: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
) -> TryOnSessionResponse:
    # Absolute private paths created by THIS request; cleaned up on any failure
    # before a successful commit.
    created_files: list[str] = []
    committed = False
    # Guest sessions get a one-time raw token; registered sessions get none.
    guest_token: str | None = None
    guest_token_hash: str | None = None
    if current_user is None:
        guest_token = generate_guest_token()
        guest_token_hash = hash_guest_token(guest_token)
    try:
        person_bytes = _read_bounded(person_image)
        person_name = process_and_store(
            person_bytes, person_image.filename or "", person_image.content_type
        )
        person_path = safe_join(settings.UPLOAD_DIR, person_name)
        created_files.append(person_path)

        clothing_bytes = _read_bounded(clothing_image)
        clothing_name = process_and_store(
            clothing_bytes, clothing_image.filename or "", clothing_image.content_type
        )
        clothing_path = safe_join(settings.UPLOAD_DIR, clothing_name)
        created_files.append(clothing_path)

        # Scan both stored inputs before processing. In dev (CLAMAV_ENABLED=False)
        # scan_file is a documented no-op; if enabled but unavailable it raises.
        try:
            person_clean = scan_file(person_path)
            clothing_clean = scan_file(clothing_path)
        except MalwareScanUnavailableError as exc:
            raise HTTPException(
                status_code=503, detail="malware scanning unavailable"
            ) from exc

        if not (person_clean and clothing_clean):
            # Malware detected in one of the inputs: reject. Files created by this
            # request are cleaned up by the outer handler (committed is False).
            raise HTTPException(status_code=400, detail="file rejected by malware scan")

        session = TryOnSession(
            user_id=current_user.id if current_user is not None else None,
            status="processing",
            guest_token_hash=guest_token_hash,
        )
        db.add(session)
        db.flush()

        db.add(UploadedImage(session_id=session.id, image_type="person", image_path=person_name))
        db.add(UploadedImage(session_id=session.id, image_type="clothing", image_path=clothing_name))

        # The processor registers its result file for cleanup the moment it is
        # created, so a mid-process failure cannot orphan it.
        outcome = get_processor().process(
            session.id, person_path, clothing_path, track=created_files.append
        )

        result = GeneratedResult(
            session_id=session.id,
            result_path=outcome.result_path,
            processing_time=outcome.processing_time,
            status=outcome.status,
        )
        db.add(result)
        session.status = outcome.status
        db.commit()
        committed = True

        # Commit succeeded: build the response. Any failure here must NOT delete
        # committed files/records.
        # A completed result is retrievable via the authorized results endpoint.
        result_url = (
            f"/api/v1/results/{result.id}" if result.status == "completed" else None
        )
        return TryOnSessionResponse(
            id=session.id,
            status=session.status,
            created_at=session.created_at,
            result=TryOnResultResponse(
                id=result.id,
                result_url=result_url,
                processing_time=result.processing_time,
                status=result.status,
            ),
            error=outcome.error,
            guest_token=guest_token,
        )
    except ImageValidationError as exc:
        if not committed:
            db.rollback()
            _cleanup_files(created_files)
        raise HTTPException(status_code=400, detail="invalid image") from exc
    except HTTPException:
        if not committed:
            db.rollback()
            _cleanup_files(created_files)
        raise
    except Exception:
        # Failure before commit: roll back (guarding rollback errors) and remove
        # only files this request created, preserving the original exception.
        if not committed:
            try:
                db.rollback()
            except Exception:
                pass
            _cleanup_files(created_files)
        raise


@router.get("/{session_id}", response_model=TryOnSessionResponse, status_code=status.HTTP_200_OK)
def get_session(
    session_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user_optional),
    x_guest_token: str | None = Header(default=None, alias="X-Guest-Token"),
) -> TryOnSessionResponse:
    # Ownership is enforced via JWT (registered) or X-Guest-Token (guest); the
    # session UUID alone never grants access. Unauthorized and nonexistent both
    # return 404 to avoid session enumeration.
    session = db.get(TryOnSession, session_id)
    if session is None or not authorize_session(session, current_user, x_guest_token):
        raise HTTPException(status_code=404, detail="session not found")

    result = session.generated_results[0] if session.generated_results else None
    result_resp = None
    if result is not None:
        result_resp = TryOnResultResponse(
            id=result.id,
            result_url=(
                f"/api/v1/results/{result.id}"
                if result.status == "completed"
                else None
            ),
            processing_time=result.processing_time,
            status=result.status,
        )
    return TryOnSessionResponse(
        id=session.id,
        status=session.status,
        created_at=session.created_at,
        result=result_resp,
        error=None,
        guest_token=None,  # never re-issued
    )