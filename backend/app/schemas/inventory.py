from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.common import IncomingOrderStatus, RiskLevel
from app.models.inventory import BatchBase, ConsumptionBase, IncomingOrderBase


class BatchCreate(BatchBase):
    """Request schema for creating a medicine batch."""


class BatchUpdate(BaseModel):
    """Partial update schema for a medicine batch."""

    quantity: int | None = Field(default=None, ge=0)
    reserved: int | None = Field(default=None, ge=0)
    expiry_date: date | None = None

    @model_validator(mode="after")
    def validate_reserved_against_quantity(self) -> "BatchUpdate":
        if self.quantity is not None and self.reserved is not None and self.reserved > self.quantity:
            raise ValueError("reserved cannot exceed quantity")
        return self


class BatchResponse(BatchBase):
    """Response schema for batch records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True)


class InventoryItemResponse(BatchResponse):
    """Enriched batch-level inventory item for GET /inventory."""

    available: int = Field(ge=0)
    facility_name: str | None = None
    medicine_name: str | None = None
    medicine_unit: str | None = None
    cold_chain: bool = False
    days_of_cover: float | None = Field(default=None, ge=0)
    risk_level: RiskLevel | None = None
    stockout_date: date | None = None
    expiry_risk_units: int | None = Field(default=None, ge=0)


class StockUpdateRequest(BaseModel):
    """Pharmacist/Admin stock update payload (absolute quantity or delta adjustment)."""

    quantity: int | None = Field(default=None, ge=0)
    quantity_delta: int | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def validate_update_fields(self) -> "StockUpdateRequest":
        if self.quantity is not None and self.quantity_delta is not None:
            raise ValueError("Provide either quantity or quantity_delta, not both")
        if self.quantity is None and self.quantity_delta is None and self.expiry_date is None:
            raise ValueError("Provide at least one of quantity, quantity_delta, or expiry_date")
        return self


class CsvRowError(BaseModel):
    """Row-level CSV validation error."""

    row: int = Field(ge=1)
    field: str | None = None
    value: str | None = None
    message: str


class CsvUploadResponse(BaseModel):
    """Summary returned by CSV import endpoints."""

    total_rows: int = Field(ge=0)
    inserted: int = Field(ge=0)
    updated: int = Field(ge=0)
    skipped: int = Field(ge=0)
    errors: list[CsvRowError] = Field(default_factory=list)


class ConsumptionCreate(ConsumptionBase):
    """Request schema for recording daily consumption."""


class ConsumptionResponse(ConsumptionBase):
    """Response schema for daily consumption records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True)


class IncomingOrderCreate(IncomingOrderBase):
    """Request schema for creating an incoming supplier order."""


class IncomingOrderUpdate(BaseModel):
    """Partial update schema for incoming orders."""

    quantity: int | None = Field(default=None, ge=0)
    expected_date: date | None = None
    status: IncomingOrderStatus | None = None

    model_config = ConfigDict(use_enum_values=True)


class IncomingOrderResponse(IncomingOrderBase):
    """Response schema for incoming order records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True, use_enum_values=True)
