import io
import os
import uuid
import warnings

from PIL import Image, UnidentifiedImageError

from app.core.config import get_settings
from app.services.storage import upload_file
from app.utils.file_utils import detect_format, safe_join

settings = get_settings()

# Map our accepted extensions to Pillow save formats.
_EXT_TO_FORMAT = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}
_FORMAT_TO_EXT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails validation."""


def _validate_extension(filename: str) -> str:
    if "." not in filename:
        raise ImageValidationError("file has no extension")
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in settings.ALLOWED_EXTENSIONS:
        raise ImageValidationError("unsupported file extension")
    return ext


def _validate_mime(content_type: str | None, detected: str) -> None:
    if content_type not in settings.ALLOWED_MIME_TYPES:
        raise ImageValidationError("unsupported MIME type")
    # Declared MIME must be consistent with the real (magic-byte) content.
    mime_family = content_type.split("/", 1)[1]  # jpeg, png, webp
    if mime_family != detected:
        raise ImageValidationError("MIME type does not match content")


def _validate_size(size: int) -> None:
    if size <= 0:
        raise ImageValidationError("empty file")
    if size > settings.max_file_size_bytes:
        raise ImageValidationError("file too large")


def _decode_and_validate(data: bytes, ext: str) -> Image.Image:
    detected = detect_format(data)
    if detected is None:
        raise ImageValidationError("unknown file signature")
    # The declared extension family must match the real content.
    ext_family = "jpeg" if ext in ("jpg", "jpeg") else ext
    if detected != ext_family:
        raise ImageValidationError("extension does not match content")

    try:
        # Treat Pillow's decompression-bomb WARNING as an error, locally scoped
        # so we do not globally suppress or alter warnings elsewhere.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            img.load()  # force full decode; catches truncated/corrupt files
    except (UnidentifiedImageError, OSError,
            Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageValidationError("corrupt or malformed image") from exc

    width, height = img.size
    if width <= 0 or height <= 0:
        raise ImageValidationError("invalid image dimensions")
    if width > settings.MAX_IMAGE_WIDTH or height > settings.MAX_IMAGE_HEIGHT:
        raise ImageValidationError("image dimensions too large")
    if width * height > settings.MAX_PIXEL_COUNT:
        raise ImageValidationError("image pixel count too high")

    return img


def _reencode(img: Image.Image, save_format: str) -> bytes:
    """Re-encode to a clean image with metadata stripped."""
    clean = Image.new(img.mode, img.size)
    clean.putdata(list(img.getdata()))
    out = io.BytesIO()
    if save_format == "JPEG":
        clean.convert("RGB").save(out, format="JPEG", quality=90)
    else:
        clean.save(out, format=save_format)
    return out.getvalue()


def process_and_store(
    data: bytes,
    filename: str,
    content_type: str | None,
    dest_dir: str | None = None,
) -> str:
    """Validate, re-encode, and privately store an image. Returns the stored filename.

    The file is written to ``dest_dir`` (default ``UPLOAD_DIR``) as a local
    working copy, then uploaded to Supabase Storage. On Vercel these
    directories must be under /tmp.
    """
    ext = _validate_extension(filename)
    _validate_size(len(data))

    detected = detect_format(data)
    if detected is None:
        raise ImageValidationError("unknown file signature")
    _validate_mime(content_type, detected)

    img = _decode_and_validate(data, ext)
    save_format = _EXT_TO_FORMAT[ext]
    clean_bytes = _reencode(img, save_format)

    target_dir = dest_dir if dest_dir is not None else settings.UPLOAD_DIR
    os.makedirs(target_dir, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}.{_FORMAT_TO_EXT[save_format]}"
    target = safe_join(target_dir, stored_name)
    tmp = target + ".part"
    try:
        with open(tmp, "wb") as fh:
            fh.write(clean_bytes)
        os.replace(tmp, target)  # atomic, avoids overwriting/partial files
        upload_file(target, f"{os.path.basename(target_dir)}/{stored_name}")
    except Exception:
        for path in (tmp, target):
            if os.path.exists(path):
                os.remove(path)
        raise
    return stored_name