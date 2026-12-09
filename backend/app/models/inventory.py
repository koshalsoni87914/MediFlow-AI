from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.common import IncomingOrderStatus, MongoDocument, validate_non_blank


class BatchBase(BaseModel):
    """Shared fields and invariants for medicine stock batches."""

    facility_id: str
    medicine_id: str
    batch_no: str
    quantity: int = Field(ge=0)
    reserved: int = Field(default=0, ge=0)
    expiry_date: date

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("facility_id", "medicine_id", "batch_no")
    @classmethod
    def validate_identifiers(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)

    @model_validator(mode="after")
    def validate_reserved_not_exceeding_quantity(self) -> "BatchBase":
        if self.reserved > self.quantity:
            raise ValueError("reserved cannot exceed quantity")
        return self


class BatchDocument(MongoDocument, BatchBase):
    """MongoDB document model for the `batches` collection."""


class ConsumptionBase(BaseModel):
    """Shared fields and validation for daily medicine consumption."""

    facility_id: str
    medicine_id: str
    date: date
    quantity: float = Field(ge=0)
    stocked_out: bool = False

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("facility_id", "medicine_id")
    @classmethod
    def validate_identifiers(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)


class ConsumptionDocument(MongoDocument, ConsumptionBase):
    """MongoDB document model for the `consumption` collection."""


class IncomingOrderBase(BaseModel):
    """Shared fields and validation for incoming supplier orders."""

    facility_id: str
    medicine_id: str
    quantity: int = Field(ge=0)
    expected_date: date
    status: IncomingOrderStatus = IncomingOrderStatus.PENDING

    model_config = ConfigDict(str_strip_whitespace=True, use_enum_values=True)

    @field_validator("facility_id", "medicine_id")
    @classmethod
    def validate_identifiers(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)


class IncomingOrderDocument(MongoDocument, IncomingOrderBase):
    """MongoDB document model for the `incoming_orders` collection."""
