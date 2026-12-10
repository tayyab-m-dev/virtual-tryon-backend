import io
import os

import pytest
from PIL import Image

from app.core.config import get_settings
from app.services.image_service import ImageValidationError, process_and_store


@pytest.fixture
def storage_dirs(tmp_path):
    settings = get_settings()
    uploads = tmp_path / "uploads"
    products = tmp_path / "product_images"
    uploads.mkdir()
    products.mkdir()
    originals = (settings.UPLOAD_DIR, settings.PRODUCT_IMAGE_DIR)
    settings.UPLOAD_DIR = str(uploads)
    settings.PRODUCT_IMAGE_DIR = str(products)
    try:
        yield {"uploads": uploads, "products": products}
    finally:
        settings.UPLOAD_DIR, settings.PRODUCT_IMAGE_DIR = originals


def _files(d):
    return set(os.listdir(d))


def _png(color=(10, 20, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, format="PNG")
    return buf.getvalue()


def test_product_image_writes_only_to_product_dir(storage_dirs):
    name = process_and_store(
        _png(), "x.png", "image/png", dest_dir=get_settings().PRODUCT_IMAGE_DIR
    )
    assert _files(storage_dirs["products"]) == {name}
    assert _files(storage_dirs["uploads"]) == set()  # uploads untouched


def test_user_image_defaults_to_upload_dir(storage_dirs):
    name = process_and_store(_png(), "x.png", "image/png")
    assert _files(storage_dirs["uploads"]) == {name}
    assert _files(storage_dirs["products"]) == set()


def test_both_use_uuid_names(storage_dirs):
    s = get_settings()
    n1 = process_and_store(_png(), "a.png", "image/png")
    n2 = process_and_store(_png(), "b.png", "image/png", dest_dir=s.PRODUCT_IMAGE_DIR)
    for n in (n1, n2):
        stem = n.split(".")[0]
        assert len(stem) == 32 and all(c in "0123456789abcdef" for c in stem)


def test_both_reject_corrupt(storage_dirs):
    s = get_settings()
    bad = b"\x89PNG\r\n\x1a\nnot-real"
    with pytest.raises(ImageValidationError):
        process_and_store(bad, "x.png", "image/png")
    with pytest.raises(ImageValidationError):
        process_and_store(bad, "x.png", "image/png", dest_dir=s.PRODUCT_IMAGE_DIR)


def test_both_reject_unsupported_extension(storage_dirs):
    s = get_settings()
    with pytest.raises(ImageValidationError):
        process_and_store(_png(), "x.gif", "image/gif")
    with pytest.raises(ImageValidationError):
        process_and_store(_png(), "x.gif", "image/gif", dest_dir=s.PRODUCT_IMAGE_DIR)


def test_both_enforce_dimension_limits(storage_dirs, oversized_image):
    s = get_settings()
    with pytest.raises(ImageValidationError):
        process_and_store(oversized_image, "x.png", "image/png")
    with pytest.raises(ImageValidationError):
        process_and_store(
            oversized_image, "x.png", "image/png", dest_dir=s.PRODUCT_IMAGE_DIR
        )


def test_atomic_cleanup_on_write_failure(storage_dirs, monkeypatch):
    s = get_settings()

    def _boom(*a, **k):
        raise OSError("replace boom")

    monkeypatch.setattr("app.services.image_service.os.replace", _boom)
    with pytest.raises(OSError):
        process_and_store(_png(), "x.png", "image/png", dest_dir=s.PRODUCT_IMAGE_DIR)
    # No final file and no leftover .part temp file.
    assert _files(storage_dirs["products"]) == set()


def test_storage_paths_do_not_overlap(storage_dirs):
    s = get_settings()
    assert os.path.abspath(s.UPLOAD_DIR) != os.path.abspath(s.PRODUCT_IMAGE_DIR)
    name = process_and_store(_png(), "x.png", "image/png", dest_dir=s.PRODUCT_IMAGE_DIR)
    assert name not in _files(storage_dirs["uploads"])


def test_client_filename_cannot_control_destination(storage_dirs):
    s = get_settings()
    name = process_and_store(
        _png(), "../../../../evil.png", "image/png", dest_dir=s.PRODUCT_IMAGE_DIR
    )
    # Stored inside the product dir with a uuid name; traversal neutralized.
    assert _files(storage_dirs["products"]) == {name}
    assert "/" not in name and "evil" not in name