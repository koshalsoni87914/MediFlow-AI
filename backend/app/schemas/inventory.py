from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.common import IncomingOrderStatus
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
