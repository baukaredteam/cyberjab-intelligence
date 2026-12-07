"""Operator API routes. This router is never included in `create_app()`."""

from fastapi import APIRouter

from app.interfaces.operator_api.ingestion_routes import router as ingestion_router

router = APIRouter(prefix="/api/operator/v1", tags=["operator"])
router.include_router(ingestion_router)
