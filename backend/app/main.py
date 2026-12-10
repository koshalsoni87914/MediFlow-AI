from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.admin import router as admin_router
from app.api.analysis import router as analysis_router
from app.api.auth import router as auth_router
from app.api.inventory import router as inventory_router
from app.api.procurement import router as procurement_router
from app.api.reference import router as reference_router
from app.api.transfers import router as transfers_router
from app.core.config import settings
from app.core.database import db_manager
from app.core.indexes import Tables
from app.schemas.health import DatabaseHealth, HealthResponse

logger = logging.getLogger(__name__)

API_ROUTERS = (
    auth_router,
    reference_router,
    inventory_router,
    admin_router,
    analysis_router,
    transfers_router,
    procurement_router,
)


async def _maybe_auto_seed_empty_db() -> None:
    """Seed empty database on initial Cloud Run boot when AUTO_SEED_SCENARIO is set."""
    scenario = settings.AUTO_SEED_SCENARIO.strip().lower()
    if scenario not in {"demo", "acceptance"}:
        return
    if not settings.DATABASE_URL.strip() or db_manager.last_error:
        return

    session = db_manager.create_session()
    try:
        count_row = await session.fetch_one(f"SELECT COUNT(*) AS cnt FROM {Tables.USERS}")
        if count_row and int(count_row["cnt"]) > 0:
            return
    finally:
        await session.close()

    from scripts.seed import build_acceptance_dataset, build_demo_dataset, seed_into_session

    dataset = (
        build_demo_dataset() if scenario == "demo" else build_acceptance_dataset()
    )
    seed_session = db_manager.create_session()
    try:
        counts = await seed_into_session(seed_session, dataset)
        logger.info("Auto-seeded empty database (%s): %s", scenario, counts)
    finally:
        await seed_session.close()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Manage startup and shutdown resources."""
    await db_manager.connect()
    await _maybe_auto_seed_empty_db()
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


@app.get("/health", response_model=HealthResponse)
@app.get("/api/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Return service and database health status."""
    db_health = DatabaseHealth(**(await db_manager.check_health()))
    overall_status = "degraded" if db_health.status == "disconnected" else "ok"
    return HealthResponse(
        status=overall_status,
        service="MediFlow AI",
        db_name=db_manager.db_name,
        database=db_health,
    )


api_router = APIRouter(prefix="/api")
for _router in API_ROUTERS:
    app.include_router(_router)
    api_router.include_router(_router)
app.include_router(api_router)


def configure_spa_routes(application: FastAPI, dist_dir: Path) -> None:
    """Serve built Vite assets and SPA fallback for non-API routes (used in Cloud Run)."""
    resolved_dist = dist_dir.resolve()
    index_file = resolved_dist / "index.html"
    if not index_file.is_file():
        return

    assets_dir = resolved_dist / "assets"
    if assets_dir.is_dir():
        application.mount("/assets", StaticFiles(directory=str(assets_dir)), name="spa-assets")

    @application.get("/", include_in_schema=False)
    async def spa_index() -> FileResponse:
        return FileResponse(index_file)

    @application.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (resolved_dist / full_path).resolve()
        if candidate.is_relative_to(resolved_dist) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index_file)


if settings.SERVE_FRONTEND:
    configure_spa_routes(app, Path(settings.FRONTEND_DIST_DIR))
