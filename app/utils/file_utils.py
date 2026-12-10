import os

# Magic-byte signatures for the formats we accept.
_JPEG = b"\xff\xd8\xff"
_PNG = b"\x89PNG\r\n\x1a\n"


def detect_format(data: bytes) -> str | None:
    """Return 'jpeg', 'png', 'webp' based on magic bytes, or None if unknown."""
    if data.startswith(_JPEG):
        return "jpeg"
    if data.startswith(_PNG):
        return "png"
    if len(data) >= 12 and data[0:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def is_safe_filename(name: str) -> bool:
    """Reject path-traversal / absolute paths in any client-supplied name."""
    if not name:
        return False
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or ".." in normalized.split("/"):
        return False
    return True


def safe_join(base_dir: str, filename: str) -> str:
    """Join base_dir and filename, guaranteeing the result stays inside base_dir."""
    base_abs = os.path.abspath(base_dir)
    target = os.path.abspath(os.path.join(base_abs, filename))
    if os.path.commonpath([base_abs, target]) != base_abs:
        raise ValueError("path traversal detected")
    return target