"""Product-image upload script (dry-run by default).

Uploads approved product images through the existing admin endpoint:
  POST /api/v1/admin/products/{product_id}/images
Multipart field name: file. Auth: Bearer JWT from VITE/ADMIN JWT env var.

No uploads occur by default. Dry-run validates the mapping and local files only.
"""

from __future__ import annotations

import argparse
import mimetypes
import os
import sys
from pathlib import Path
from typing import Iterable

import requests

# Product name -> (product_id_placeholder, image file path relative to archive).
# product_id is unknown until the catalogue is seeded; the script resolves it
# at runtime via GET /api/v1/products by name + category, or accepts a mapping.
IMAGE_ARCHIVE = Path(__file__).resolve().parent.parent / "project-images" / "project-images"

PRODUCT_IMAGE_MAP: dict[str, str] = {
    "Ivory Tailored Blazer": "clothing/ivory-tailored-blazer.jpg",
    "Midnight Silk Shirt": "clothing/midnight-silk-shirt.jpg",
    "Sculpted Wool Coat": "clothing/sculpted-wool-coat.jpg",
    "Sage Knit Sweater": "clothing/sage-knit-sweater.jpg",
    "Monochrome Pleated Dress": "clothing/monochrome-pleated-dress.jpg",
    "Embroidered Kurta": "clothing/embroidered-kurta.jpg",
    "Classic Denim": "clothing/classic-denim.jpg",
    "Black Tailored Trousers": "clothing/black-tailored-trousers--sports-studio-set.jpg",
    "Crimson Evening Gown": "clothing/crimson-evening-gown.jpg",
    "Sports Studio Set": "clothing/black-tailored-trousers--sports-studio-set.jpg",
    "Soft Ribbed Headband": "headwear/soft-ribbed-headband.jpg",
    "Stone Wool Beanie": "headwear/stone-wool-beanie.jpg",
    "Almond Acetate Sunglasses": "headwear/almond-acetate-sunglasses.jpg",
    "Silk Square Scarf": "headwear/silk-square-scarf.jpg",
    "Sculptural Gold Hoops": "jewelry/sculptural-gold-hoops.jpg",
    "Fine Chain Necklace": "jewelry/fine-chain-necklace.jpg",
    "Signature Timepiece": "jewelry/signature-timepiece.jpg",
    "Leather Cuff Bracelet": "jewelry/leather-cuff-bracelet.jpg",
    "Textured Cashmere Cape": "outerwear/textured-cashmere-cape.jpg",
    "Printed Silk Stole": "outerwear/printed-silk-stole.jpg",
    "Minimal Leather Trainers": "footwear/minimal-leather-trainers.jpg",
    "Polished Oxford": "footwear/polished-oxford.jpg",
    "Structured Day Bag": "bags/structured-day-bag.jpg",
    "Travel Canvas Backpack": "bags/travel-canvas-backpack.jpg",
}

CATEGORY_BY_PRODUCT: dict[str, str] = {
    "Ivory Tailored Blazer": "clothing",
    "Midnight Silk Shirt": "clothing",
    "Sculpted Wool Coat": "clothing",
    "Sage Knit Sweater": "clothing",
    "Monochrome Pleated Dress": "clothing",
    "Embroidered Kurta": "clothing",
    "Classic Denim": "clothing",
    "Black Tailored Trousers": "clothing",
    "Crimson Evening Gown": "clothing",
    "Sports Studio Set": "clothing",
    "Soft Ribbed Headband": "headwear",
    "Stone Wool Beanie": "headwear",
    "Almond Acetate Sunglasses": "headwear",
    "Silk Square Scarf": "headwear",
    "Sculptural Gold Hoops": "jewelry",
    "Fine Chain Necklace": "jewelry",
    "Signature Timepiece": "jewelry",
    "Leather Cuff Bracelet": "jewelry",
    "Textured Cashmere Cape": "outerwear",
    "Printed Silk Stole": "outerwear",
    "Minimal Leather Trainers": "footwear",
    "Polished Oxford": "footwear",
    "Structured Day Bag": "bags",
    "Travel Canvas Backpack": "bags",
}

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_FILE_SIZE_MB = 10


def _resolve_base_url() -> str:
    base = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    return base


def _resolve_jwt() -> str | None:
    token = os.getenv("ADMIN_JWT") or os.getenv("VITE_ADMIN_JWT")
    if not token:
        return None
    return token


def _validate_mapping() -> list[str]:
    errors: list[str] = []
    for product_name, rel_path in PRODUCT_IMAGE_MAP.items():
        full_path = IMAGE_ARCHIVE / rel_path
        if not full_path.is_file():
            errors.append(f"{product_name}: missing file {rel_path}")
            continue
        if full_path.suffix.lower() not in ALLOWED_EXTENSIONS:
            errors.append(f"{product_name}: unsupported extension {full_path.suffix}")
        size_mb = full_path.stat().st_size / (1024 * 1024)
        if size_mb > MAX_FILE_SIZE_MB:
            errors.append(f"{product_name}: file too large ({size_mb:.1f} MB)")
    return errors


def _dry_run() -> int:
    print("Mode: DRY-RUN (no uploads)")
    print(f"Image archive: {IMAGE_ARCHIVE}")
    print(f"Products to map: {len(PRODUCT_IMAGE_MAP)}")
    print()
    errors = _validate_mapping()
    for product_name, rel_path in sorted(PRODUCT_IMAGE_MAP.items()):
        full_path = IMAGE_ARCHIVE / rel_path
        status = "OK" if full_path.is_file() else "MISSING"
        size = f"{full_path.stat().st_size / 1024:.1f} KB" if full_path.is_file() else "-"
        print(f"  [{status}] {product_name:35} {rel_path:55} {size}")
    print()
    unique_files = sorted(set(PRODUCT_IMAGE_MAP.values()))
    print(f"Unique source files: {len(unique_files)}")
    print(f"Products sharing files: Black Tailored Trousers + Sports Studio Set")
    if errors:
        print(f"Validation errors ({len(errors)}):")
        for err in errors:
            print(f"  ! {err}")
        return 1
    print("Mapping valid: all 23 source files exist and pass validation checks.")
    return 0


def _get_product_id(session: requests.Session, base_url: str, product_name: str, category: str) -> int | None:
    """Fetch product ID by name, searching all paginated pages."""
    page = 1
    total_pages = 1
    found_product = None

    while page <= total_pages:
        try:
            resp = session.get(
                f"{base_url}/api/v1/products",
                params={"category_id": None, "page": page, "page_size": 100},
                timeout=(5, 60),
            )
        except requests.Timeout:
            print(f"  ! {product_name}: request timed out while listing products (page {page})")
            return None
        except requests.RequestException as exc:
            print(f"  ! {product_name}: failed to list products: {exc}")
            return None
        if resp.status_code != 200:
            print(f"  ! {product_name}: product list returned {resp.status_code}")
            return None

        data = resp.json()
        items = data.get("items", [])
        total_pages = data.get("total_pages", 1)

        for item in items:
            if item.get("name") == product_name:
                if found_product is not None:
                    print(f"  ! {product_name}: duplicate product name found in catalogue")
                    return None
                found_product = item["id"]

        page += 1

    if found_product is None:
        print(f"  ! {product_name}: product not found in catalogue after checking {total_pages} page(s)")
        return None
    return found_product


def _get_product_images(session: requests.Session, base_url: str, product_id: int) -> list[str]:
    """Fetch existing image URLs for a product.

    Returns list of image URLs on success.
    Raises RuntimeError on any failure (network, non-200, invalid response).
    """
    try:
        resp = session.get(
            f"{base_url}/api/v1/products/{product_id}",
            timeout=(5, 60),
        )
    except requests.Timeout as exc:
        raise RuntimeError(f"product {product_id}: request timed out while fetching product details") from exc
    except requests.RequestException as exc:
        raise RuntimeError(f"product {product_id}: failed to fetch product details: {exc}") from exc
    if resp.status_code != 200:
        raise RuntimeError(f"product {product_id}: product detail returned {resp.status_code}")
    data = resp.json()
    images = data.get("images")
    if not isinstance(images, list):
        raise RuntimeError(f"product {product_id}: invalid response format - 'images' not a list")
    return images


def _should_skip_upload(
    product_name: str, rel_path: str, existing_images: list[str]
) -> tuple[bool, str]:
    """Determine if upload should be skipped due to existing images.

    Returns (should_skip, reason).

    The API does not expose original filenames or content hashes for existing images,
    only URLs like /api/v1/products/{id}/images/{image_id}. We cannot confidently
    match an existing image to the expected source file. Therefore, if a product
    already has any images, we skip to avoid accidental duplicates.
    """

    if existing_images:
        return True, f"product already has {len(existing_images)} image(s); cannot match to source file"

    return False, ""


_MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def _upload_image(session: requests.Session, base_url: str, product_id: int, product_name: str, rel_path: str) -> bool:
    full_path = IMAGE_ARCHIVE / rel_path
    mime_type = _MIME_TYPES.get(full_path.suffix.lower())
    if mime_type is None:
        print(f"  ! {product_name}: unsupported file extension {full_path.suffix}")
        return False
    try:
        with open(full_path, "rb") as fh:
            files = {"file": (full_path.name, fh, mime_type)}
            resp = session.post(
                f"{base_url}/api/v1/admin/products/{product_id}/images",
                files=files,
                timeout=(5, 60),
            )
    except requests.Timeout:
        print(f"  ! {product_name}: upload request timed out")
        return False
    except requests.RequestException as exc:
        print(f"  ! {product_name}: upload request failed: {exc}")
        return False

    if resp.status_code == 201:
        data = resp.json()
        print(f"  [OK] {product_name}: image {data.get('id')} -> {data.get('image_url')}")
        return True
    print(f"  ! {product_name}: upload failed ({resp.status_code}) {resp.text[:200]}")
    return False


def _apply(base_url: str, jwt: str | None) -> int:

    if jwt is None:
        print("ERROR: ADMIN_JWT (or VITE_ADMIN_JWT) environment variable is required for real uploads.")
        print("       Do not hardcode tokens. Export the variable before running with --apply.")
        return 1

    print(f"Mode: APPLY (uploading to {base_url})")
    errors = _validate_mapping()
    if errors:
        print("Dry-run validation failed; aborting apply:")
        for err in errors:
            print(f"  ! {err}")
        return 1

    session = requests.Session()
    session.headers.update({"Authorization": f"Bearer {jwt}"})
    success = 0
    failure = 0
    skipped = 0

    for product_name, rel_path in PRODUCT_IMAGE_MAP.items():
        category = CATEGORY_BY_PRODUCT[product_name]
        product_id = _get_product_id(session, base_url, product_name, category)
        if product_id is None:
            failure += 1
            continue

        # Check for existing images to prevent duplicate uploads
        try:
            existing_images = _get_product_images(session, base_url, product_id)
        except RuntimeError as exc:
            print(f"  ! {product_name}: {exc}")
            failure += 1
            continue

        should_skip, reason = _should_skip_upload(product_name, rel_path, existing_images)
        if should_skip:
            print(f"  [SKIP] {product_name}: {reason}")
            skipped += 1
            continue

        if _upload_image(session, base_url, product_id, product_name, rel_path):
            success += 1
        else:
            failure += 1

    print()
    print(f"Summary: {success} uploaded, {failure} failed, {skipped} skipped (already have images).")
    return 0 if failure == 0 else 1


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Upload product images via the admin API.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Perform real uploads. Requires ADMIN_JWT env var and a running backend.",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="Backend base URL (default: http://127.0.0.1:8000).",
    )
    args = parser.parse_args(argv)

    base_url = args.base_url or _resolve_base_url()

    if args.apply:
        return _apply(base_url, _resolve_jwt())
    return _dry_run()


if __name__ == "__main__":
    sys.exit(main())
