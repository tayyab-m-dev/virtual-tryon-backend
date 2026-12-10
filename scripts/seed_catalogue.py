"""Idempotent catalogue seeder (dry-run by default).

Creates missing categories and products using the existing SQLAlchemy models.
No database writes occur unless --apply is explicitly passed.
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from typing import Iterable

from app.core.config import get_settings
from app.database.connection import SessionLocal, engine
from app.models.category import Category
from app.models.product import Product

# Exact six categories from the approved frontend catalogue.
CATEGORIES: list[str] = [
    "clothing",
    "headwear",
    "jewelry",
    "outerwear",
    "footwear",
    "bags",
]

# (name, category, price) for the 24 approved frontend products.
# Prices are Decimal values without currency symbols. Descriptions are NULL.
PRODUCTS: list[tuple[str, str, Decimal]] = [
    ("Ivory Tailored Blazer", "clothing", Decimal("248.00")),
    ("Midnight Silk Shirt", "clothing", Decimal("186.00")),
    ("Sculpted Wool Coat", "clothing", Decimal("420.00")),
    ("Sage Knit Sweater", "clothing", Decimal("164.00")),
    ("Monochrome Pleated Dress", "clothing", Decimal("295.00")),
    ("Embroidered Kurta", "clothing", Decimal("210.00")),
    ("Classic Denim", "clothing", Decimal("138.00")),
    ("Black Tailored Trousers", "clothing", Decimal("192.00")),
    ("Crimson Evening Gown", "clothing", Decimal("510.00")),
    ("Sports Studio Set", "clothing", Decimal("156.00")),
    ("Soft Ribbed Headband", "headwear", Decimal("42.00")),
    ("Stone Wool Beanie", "headwear", Decimal("58.00")),
    ("Almond Acetate Sunglasses", "headwear", Decimal("175.00")),
    ("Silk Square Scarf", "headwear", Decimal("96.00")),
    ("Sculptural Gold Hoops", "jewelry", Decimal("220.00")),
    ("Fine Chain Necklace", "jewelry", Decimal("180.00")),
    ("Signature Timepiece", "jewelry", Decimal("340.00")),
    ("Leather Cuff Bracelet", "jewelry", Decimal("125.00")),
    ("Textured Cashmere Cape", "outerwear", Decimal("360.00")),
    ("Printed Silk Stole", "outerwear", Decimal("145.00")),
    ("Minimal Leather Trainers", "footwear", Decimal("210.00")),
    ("Polished Oxford", "footwear", Decimal("280.00")),
    ("Structured Day Bag", "bags", Decimal("390.00")),
    ("Travel Canvas Backpack", "bags", Decimal("235.00")),
]

# Image file mapping (23 unique source files for 24 products).
# Black Tailored Trousers and Sports Studio Set share one source file.
IMAGE_FILES: dict[str, str] = {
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


def _categories_in_db(session) -> dict[str, Category]:
    return {c.name: c for c in session.query(Category).all()}


def _products_in_db(session) -> dict[tuple[str, int], Product]:
    return {(p.name, p.category_id): p for p in session.query(Product).all()}


def seed(dry_run: bool = True) -> None:
    settings = get_settings()
    print(f"Database: {settings.DATABASE_URL.split('@')[-1] if '@' in settings.DATABASE_URL else '<configured>'}")
    print(f"Mode: {'DRY-RUN (no writes)' if dry_run else 'APPLY'}")
    print(f"Categories to ensure: {', '.join(CATEGORIES)}")
    print(f"Products to ensure: {len(PRODUCTS)}")
    print()

    session = SessionLocal()
    try:
        existing_categories = _categories_in_db(session)
        new_categories = [name for name in CATEGORIES if name not in existing_categories]

        # Report existing categories
        if existing_categories:
            print(f"Existing categories ({len(existing_categories)}):")
            for name in sorted(existing_categories.keys()):
                print(f"  = {name}")

        if new_categories:
            print(f"Categories to create ({len(new_categories)}):")
            for name in new_categories:
                print(f"  + {name}")
            if not dry_run:
                session.add_all([Category(name=name) for name in new_categories])
                session.flush()
        else:
            print("Categories: all six already exist. Skipping creation.")

        # Re-read category IDs after potential creation.
        categories = _categories_in_db(session)

        # In dry-run mode, simulate that the new categories will exist so the
        # product report reflects what would actually be created on --apply.
        if dry_run:
            next_id = max([c.id for c in categories.values()] or [0]) + 1
            for name in new_categories:
                categories[name] = Category(name=name, id=next_id)
                next_id += 1

        existing_products = _products_in_db(session)
        new_products = []
        skipped_products = []
        price_mismatches = []

        # Build a lookup for approved prices by (name, category_name)
        approved_prices = {(name, cat): price for name, cat, price in PRODUCTS}

        for name, category_name, price in PRODUCTS:
            category = categories.get(category_name)
            if category is None:
                print(f"  SKIP {name}: category '{category_name}' missing")
                skipped_products.append((name, category_name, str(price), "missing category"))
                continue
            key = (name, category.id)
            if key in existing_products:
                existing_product = existing_products[key]
                # Compare prices
                if existing_product.price != price:
                    price_mismatches.append((
                        name,
                        category_name,
                        str(existing_product.price),
                        str(price)
                    ))
                skipped_products.append((name, category_name, str(price), "already exists"))
                continue
            new_products.append((name, category.id, price))

        if new_products:
            print(f"Products to create ({len(new_products)}):")
            for name, category_id, price in new_products:
                category_name = next(c for c, cat in categories.items() if cat.id == category_id)
                image = IMAGE_FILES.get(name, "<none>")
                print(f"  + {name} | {category_name} | {price} | image: {image}")
            if not dry_run:
                session.add_all(
                    [
                        Product(name=name, description=None, category_id=category_id, price=price)
                        for name, category_id, price in new_products
                    ]
                )
                session.flush()
        else:
            print("Products: none to create.")

        # Report price mismatches
        if price_mismatches:
            print()
            print(f"Price mismatches ({len(price_mismatches)}):")
            for name, category_name, existing_price, approved_price in price_mismatches:
                print(f"  ! {name} | {category_name} | existing: {existing_price} | approved: {approved_price}")
                print(f"      -> Product unchanged; manual review required")

        print()
        print(f"Skipped products ({len(skipped_products)}):")
        for name, category_name, price, reason in skipped_products:
            print(f"  - {name} | {category_name} | {price} | {reason}")

        print()
        print("Summary:")
        print(f"  Existing categories: {len(existing_categories)}")
        print(f"  New categories:      {len(new_categories)}")
        print(f"  New products:        {len(new_products)}")
        print(f"  Skipped products:    {len(skipped_products)}")
        print(f"  Price mismatches:    {len(price_mismatches)}")

        if not dry_run:
            session.commit()
            print("Changes committed.")
        else:
            print("Dry-run complete: no database writes performed.")
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed catalogue categories and products.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist changes to the database. Default is dry-run (no writes).",
    )
    args = parser.parse_args(argv)

    seed(dry_run=not args.apply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
