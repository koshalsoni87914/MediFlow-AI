from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import MongoDocument, UserRole, validate_email_address, validate_non_blank


class UserBase(BaseModel):
    """Shared fields and validation for users."""

    name: str
    email: str
    role: UserRole
    facility_id: str | None = None

    model_config = ConfigDict(str_strip_whitespace=True, use_enum_values=True)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return validate_non_blank(value, "name")

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return validate_email_address(value)


class UserDocument(MongoDocument, UserBase):
    """MongoDB document model for the `users` collection."""

    password_hash: str = Field(min_length=1)
