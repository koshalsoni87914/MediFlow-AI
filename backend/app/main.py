from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.admin import router as admin_router
from app.api.analysis import router as analysis_router
from app.api.auth import router as auth_router
from app.api.inventory import router as inventory_router
from app.api.procurement import router as procurement_router
from app.api.reference import router as reference_router
from app.api.transfers import router as transfers_router
from app.core.config import settings
from app.core.database import db_manager
from app.schemas.health import DatabaseHealth, HealthResponse


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Manage startup and shutdown resources."""
    await db_manager.connect()
    try:
        yield
    finally:
        await db_manager.close()


app = FastAPI(title="MediFlow AI API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.FRONTEND_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(reference_router)
app.include_router(inventory_router)
app.include_router(admin_router)
app.include_router(analysis_router)
app.include_router(transfers_router)
app.include_router(procurement_router)


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Return service and Supabase PostgreSQL database health status."""
    db_health = DatabaseHealth(**(await db_manager.check_health()))
    overall_status = "degraded" if db_health.status == "disconnected" else "ok"
    return HealthResponse(
        status=overall_status,
        service="MediFlow AI",
        db_name=db_manager.db_name,
        database=db_health,
    )
