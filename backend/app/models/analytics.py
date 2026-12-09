from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import MongoDocument, RiskLevel, validate_non_blank


class ForecastBase(BaseModel):
    """Shared fields and validation for demand forecasts."""

    facility_id: str
    medicine_id: str
    run_id: str
    daily_values: list[float]
    model: str
    error: float = Field(ge=0)
    baseline_error: float | None = Field(default=None, ge=0)
    xgboost_error: float | None = Field(default=None, ge=0)

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("facility_id", "medicine_id", "run_id", "model")
    @classmethod
    def validate_identifiers(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)

    @field_validator("daily_values")
    @classmethod
    def validate_non_negative_daily_values(cls, values: list[float]) -> list[float]:
        if any(v < 0 for v in values):
            raise ValueError("Forecast daily_values cannot contain negative numbers")
        return values


class ForecastDocument(MongoDocument, ForecastBase):
    """MongoDB document model for the `forecasts` collection."""


class RiskBase(BaseModel):
    """Shared fields and validation for stockout and expiry risk records."""

    facility_id: str
    medicine_id: str
    level: RiskLevel
    stockout_date: date | None = None
    expiry_units: int = Field(default=0, ge=0)
    run_id: str | None = None
    days_of_cover: float | None = Field(default=None, ge=0)
    analyzed_at: datetime | None = None
    explanation: str | None = None

    model_config = ConfigDict(str_strip_whitespace=True, use_enum_values=True)

    @field_validator("facility_id", "medicine_id")
    @classmethod
    def validate_identifiers(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)


class RiskDocument(MongoDocument, RiskBase):
    """MongoDB document model for the `risks` collection."""


class ProcurementBase(BaseModel):
    """Shared fields and validation for purchase recommendations."""

    facility_id: str
    medicine_id: str
    quantity: int = Field(ge=0)
    order_by: date
    run_id: str
    usable_stock: int = Field(default=0, ge=0)
    incoming_orders_qty: int = Field(default=0, ge=0)
    approved_inbound_qty: int = Field(default=0, ge=0)
    explanation: str | None = None

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("facility_id", "medicine_id", "run_id")
    @classmethod
    def validate_identifiers(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)


class ProcurementDocument(MongoDocument, ProcurementBase):
    """MongoDB document model for the `procurement` collection."""


class SettingsBase(BaseModel):
    """Shared fields and validation for configurable analysis thresholds."""

    safety_days: int = Field(default=7, ge=0)
    max_distance_km: float = Field(default=100.0, gt=0)
    min_shelf_life_days: int = Field(default=14, ge=0)
    review_days: int = Field(default=14, ge=0)
    donor_surplus_horizon_days: int = Field(default=30, ge=1)
    critical_days: int = Field(default=7, ge=0)
    watch_buffer_days: int = Field(default=14, ge=0)


class SettingsDocument(MongoDocument, SettingsBase):
    """MongoDB document model for the `settings` collection."""
