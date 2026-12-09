from pydantic import BaseModel, ConfigDict, Field

from app.models.transfers import TransferBase


class TransferCreate(TransferBase):
    """Request schema for creating a transfer proposal."""


class TransferActionRequest(BaseModel):
    """Request schema for transfer state transition actions."""

    note: str | None = None


class TransferResponse(TransferBase):
    """Response schema for transfer records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True, use_enum_values=True)
