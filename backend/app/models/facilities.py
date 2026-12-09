from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import MongoDocument, validate_non_blank


class FacilityBase(BaseModel):
    """Shared fields and validation for healthcare facilities."""

    name: str
    type: str
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    has_cold_storage: bool = False

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("name", "type")
    @classmethod
    def validate_strings(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)


class FacilityDocument(MongoDocument, FacilityBase):
    """MongoDB document model for the `facilities` collection."""
