from pydantic import BaseModel, ConfigDict, Field

from app.models.analytics import ForecastBase, ProcurementBase, RiskBase, SettingsBase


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
