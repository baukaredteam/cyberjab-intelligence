"""Operator API routes. This router is never included in `create_app()`."""

from fastapi import APIRouter

from app.interfaces.operator_api.budget_routes import router as budget_router
from app.interfaces.operator_api.drain_routes import router as drain_router
from app.interfaces.operator_api.ingestion_routes import router as ingestion_router
from app.interfaces.operator_api.jobs_routes import router as jobs_router

router = APIRouter(prefix="/api/operator/v1", tags=["operator"])
router.include_router(ingestion_router)
router.include_router(jobs_router)
router.include_router(budget_router)
router.include_router(drain_router)
