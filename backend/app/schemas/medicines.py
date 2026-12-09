from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import validate_non_blank
from app.models.medicines import MedicineBase


class MedicineCreate(MedicineBase):
    """Request schema for creating a medicine."""


class MedicineUpdate(BaseModel):
    """Partial update schema for medicines."""

    name: str | None = None
    form: str | None = None
    unit: str | None = None
    pack_size: int | None = Field(default=None, ge=1)
    cold_chain: bool | None = None
    lead_time_days: int | None = Field(default=None, ge=0)

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("name", "form", "unit")
    @classmethod
    def validate_optional_strings(cls, value: str | None, info) -> str | None:
        return validate_non_blank(value, info.field_name) if value is not None else None


class MedicineResponse(MedicineBase):
    """Response schema for medicine records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True)
