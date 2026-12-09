from datetime import date, datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.common import MongoDocument, TransferStatus, validate_non_blank


class TransferBatchLine(BaseModel):
    """Batch-level allocation line within a transfer."""

    batch_id: str | None = None
    batch_no: str
    quantity: int = Field(ge=0)
    expiry_date: date | None = None

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("batch_no")
    @classmethod
    def validate_batch_no(cls, value: str) -> str:
        return validate_non_blank(value, "batch_no")


class TransferHistoryEntry(BaseModel):
    """Audit trail entry for a transfer state transition."""

    status: TransferStatus
    changed_by: str | None = None
    note: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    model_config = ConfigDict(str_strip_whitespace=True, use_enum_values=True)


class TransferBase(BaseModel):
    """Shared fields and validation for inter-facility transfers."""

    from_id: str
    to_id: str
    medicine_id: str
    batch_lines: list[TransferBatchLine] = Field(default_factory=list)
    quantity: int = Field(ge=0)
    status: TransferStatus = TransferStatus.PROPOSED
    reason: str
    history: list[TransferHistoryEntry] = Field(default_factory=list)
    run_id: str | None = None
    distance_km: float | None = Field(default=None, ge=0)
    transit_days: int | None = Field(default=None, ge=0)
    arrival_date: date | None = None
    arrives_after_stockout: bool = False
    explanation: str | None = None

    model_config = ConfigDict(str_strip_whitespace=True, use_enum_values=True)

    @field_validator("from_id", "to_id", "medicine_id", "reason")
    @classmethod
    def validate_required_strings(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)

    @model_validator(mode="after")
    def validate_transfer_invariants(self) -> "TransferBase":
        if self.from_id == self.to_id:
            raise ValueError("from_id and to_id must be different facilities")
        if self.batch_lines:
            lines_total = sum(line.quantity for line in self.batch_lines)
            if lines_total != self.quantity:
                raise ValueError("Sum of batch_lines quantities must equal transfer quantity")
        return self


class TransferDocument(MongoDocument, TransferBase):
    """MongoDB document model for the `transfers` collection."""
