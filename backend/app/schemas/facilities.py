from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import validate_non_blank
from app.models.facilities import FacilityBase


class FacilityCreate(FacilityBase):
    """Request schema for creating a facility."""


class FacilityUpdate(BaseModel):
    """Partial update schema for facilities."""

    name: str | None = None
    type: str | None = None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    has_cold_storage: bool | None = None

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("name", "type")
    @classmethod
    def validate_optional_strings(cls, value: str | None, info) -> str | None:
        return validate_non_blank(value, info.field_name) if value is not None else None


class FacilityResponse(FacilityBase):
    """Response schema for facility records."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True)
