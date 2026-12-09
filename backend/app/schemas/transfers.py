from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from app.models.transfers import TransferBase


class TransferAction(str, Enum):
    """Supported transfer workflow actions."""

    APPROVE = "approve"
    REJECT = "reject"
    CANCEL = "cancel"
    DISPATCH = "dispatch"
    RECEIVE = "receive"


class TransferCreate(TransferBase):
    """Request schema for creating a transfer proposal."""


class TransferActionRequest(BaseModel):
    """Request schema for transfer state transition actions."""

    note: str | None = None


class TransferResponse(TransferBase):
    """Response schema for transfer records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True, use_enum_values=True)


class TransferItemResponse(TransferResponse):
    """Enriched transfer record returned by GET /transfers."""

    from_name: str | None = None
    to_name: str | None = None
    medicine_name: str | None = None
    medicine_unit: str | None = None
    cold_chain: bool = False
    allowed_actions: list[str] = Field(default_factory=list)
