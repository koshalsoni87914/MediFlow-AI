from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import MongoDocument, validate_non_blank


class MedicineBase(BaseModel):
    """Shared fields and validation for medicines."""

    name: str
    form: str
    unit: str
    pack_size: int = Field(ge=1)
    cold_chain: bool = False
    lead_time_days: int = Field(ge=0)

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("name", "form", "unit")
    @classmethod
    def validate_strings(cls, value: str, info) -> str:
        return validate_non_blank(value, info.field_name)


class MedicineDocument(MongoDocument, MedicineBase):
    """MongoDB document model for the `medicines` collection."""
