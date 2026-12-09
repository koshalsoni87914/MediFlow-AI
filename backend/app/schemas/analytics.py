from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.analytics import ForecastBase, ProcurementBase, RiskBase, SettingsBase
from app.models.common import RiskLevel
from app.schemas.inventory import BatchResponse


class ForecastCreate(ForecastBase):
    """Request schema for saving a demand forecast."""


class ForecastResponse(ForecastBase):
    """Response schema for demand forecast records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True)


class RiskCreate(RiskBase):
    """Request schema for saving a stockout/expiry risk assessment."""


class RiskResponse(RiskBase):
    """Response schema for risk assessment records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True, use_enum_values=True)


class ProcurementCreate(ProcurementBase):
    """Request schema for saving a procurement recommendation."""


class ProcurementResponse(ProcurementBase):
    """Response schema for procurement recommendation records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True)


class SettingsUpdate(BaseModel):
    """Partial update schema for configurable threshold settings."""

    safety_days: int | None = Field(default=None, ge=0)
    max_distance_km: float | None = Field(default=None, gt=0)
    min_shelf_life_days: int | None = Field(default=None, ge=0)
    review_days: int | None = Field(default=None, ge=0)
    donor_surplus_horizon_days: int | None = Field(default=None, ge=1)
    critical_days: int | None = Field(default=None, ge=0)
    watch_buffer_days: int | None = Field(default=None, ge=0)


class SettingsResponse(SettingsBase):
    """Response schema for platform threshold settings."""

    id: str | None = Field(default=None, alias="_id")

    model_config = ConfigDict(populate_by_name=True)


class AnalysisRunResponse(BaseModel):
    """Summary returned by POST /analysis/run."""

    run_id: str
    reference_today: date
    analyzed_at: datetime
    pairs_analyzed: int = Field(ge=0)
    risk_counts: dict[str, int]
    model_counts: dict[str, int] = Field(default_factory=dict)
    total_expiry_risk_units: int = Field(ge=0)
    transfers_proposed: int = Field(default=0, ge=0)
    procurement_recommended: int = Field(default=0, ge=0)
    duration_ms: int = Field(ge=0)


class RiskItemResponse(RiskResponse):
    """Enriched risk record returned by GET /risks."""

    facility_name: str | None = None
    medicine_name: str | None = None
    medicine_unit: str | None = None
    lead_time_days: int | None = None
    cold_chain: bool = False
    usable_stock: int = Field(default=0, ge=0)


class ForecastPoint(BaseModel):
    """Single dated forecast point."""

    date: date
    demand: float = Field(ge=0)


class ConsumptionHistoryPoint(BaseModel):
    """Single historical consumption point."""

    date: date
    quantity: float = Field(ge=0)
    stocked_out: bool = False


class ForecastDetailResponse(BaseModel):
    """Detailed forecast, consumption history, and risk status for a facility and medicine."""

    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    medicine_unit: str
    cold_chain: bool
    lead_time_days: int
    reference_today: date
    usable_stock: int = Field(default=0, ge=0)
    forecast: ForecastResponse
    forecast_points: list[ForecastPoint]
    risk: RiskResponse | None = None
    history: list[ConsumptionHistoryPoint]
    batches: list[BatchResponse] = Field(default_factory=list)


class DashboardActionItem(BaseModel):
    """Ranked shortage or expiry action item for the dashboard."""

    rank: int = Field(ge=1)
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    medicine_unit: str
    cold_chain: bool = False
    lead_time_days: int
    level: RiskLevel
    stockout_date: date | None = None
    days_of_cover: float | None = Field(default=None, ge=0)
    expiry_units: int = Field(default=0, ge=0)
    usable_stock: int = Field(default=0, ge=0)
    action_type: str
    summary: str
    explanation: str | None = None


class DashboardResponse(BaseModel):
    """Summary metrics and ranked actions returned by GET /dashboard."""

    critical_shortages: int = Field(ge=0)
    high_risks: int = Field(ge=0)
    watch_risks: int = Field(ge=0)
    units_at_expiry_risk: int = Field(ge=0)
    pending_approvals: int = Field(ge=0)
    total_pairs_monitored: int = Field(ge=0)
    last_run_id: str | None = None
    last_run_at: datetime | None = None
    reference_today: date | None = None
    ranked_actions: list[DashboardActionItem] = Field(default_factory=list)


class ProcurementItemResponse(ProcurementResponse):
    """Enriched purchase recommendation returned by GET /procurement."""

    facility_name: str | None = None
    medicine_name: str | None = None
    medicine_unit: str | None = None
    pack_size: int | None = None
    lead_time_days: int | None = None
    cold_chain: bool = False
    is_overdue: bool = False
    order_by_label: str = ""
