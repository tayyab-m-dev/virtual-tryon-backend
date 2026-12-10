from fastapi import APIRouter

from app.api.v1 import (
    admin,
    auth,
    categories,
    images,
    product_images,
    products,
    results,
    tryon,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(admin.router)
api_router.include_router(auth.router)
api_router.include_router(categories.router)
api_router.include_router(products.router)
api_router.include_router(product_images.router)
api_router.include_router(images.router)
api_router.include_router(tryon.router)
api_router.include_router(results.router)