from fastapi import APIRouter, Depends, Query
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import (
    assert_facility_access,
    facility_scope_filter,
    require_any_authenticated,
    require_officer_or_admin,
)
from app.core.database import get_db
from app.models import RiskLevel, UserDocument
from app.schemas import (
    AnalysisRunResponse,
    DashboardResponse,
    ForecastDetailResponse,
    PaginatedResponse,
    RiskItemResponse,
)
from app.services.analysis_service import (
    get_dashboard_summary,
    get_forecast_detail,
    list_enriched_risks,
    run_baseline_analysis,
)

router = APIRouter(tags=["analysis"])


@router.get("/dashboard", response_model=DashboardResponse)
async def read_dashboard(
    current_user: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> DashboardResponse:
    """Return dashboard counts, last analysis run info, and ranked action list."""
    return await get_dashboard_summary(db, current_user)


@router.post("/analysis/run", response_model=AnalysisRunResponse)
async def trigger_analysis(
    _: UserDocument = Depends(require_officer_or_admin),
    db: AsyncDatabase = Depends(get_db),
) -> AnalysisRunResponse:
    """Run demand forecast and FEFO risk analysis across all facilities and medicines."""
    return await run_baseline_analysis(db)


@router.get("/risks", response_model=PaginatedResponse[RiskItemResponse])
async def list_risks(
    facility_id: str | None = Query(default=None),
    medicine_id: str | None = Query(default=None),
    level: RiskLevel | None = Query(default=None),
    expiry_risk_only: bool = Query(default=False),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    current_user: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> PaginatedResponse[RiskItemResponse]:
    """List stockout and expiry risks scoped by user role, sorted by severity."""
    scope = facility_scope_filter(current_user, facility_id)
    items, total, pages = await list_enriched_risks(
        db,
        scope,
        medicine_id=medicine_id,
        level=level,
        expiry_risk_only=expiry_risk_only,
        search=search,
        page=page,
        page_size=page_size,
    )
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


@router.get("/forecasts/{facility}/{medicine}", response_model=ForecastDetailResponse)
async def read_forecast_detail(
    facility: str,
    medicine: str,
    current_user: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> ForecastDetailResponse:
    """Return latest forecast, consumption history, and risk status for a facility and medicine."""
    assert_facility_access(current_user, facility)
    return await get_forecast_detail(db, facility, medicine)
