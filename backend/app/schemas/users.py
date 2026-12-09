from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import UserRole, validate_email_address, validate_non_blank
from app.models.users import UserBase


class UserCreate(UserBase):
    """Request schema for creating a user."""

    password: str = Field(min_length=8)


class UserUpdate(BaseModel):
    """Partial update schema for users."""

    name: str | None = None
    email: str | None = None
    role: UserRole | None = None
    facility_id: str | None = None
    password: str | None = Field(default=None, min_length=8)

    model_config = ConfigDict(str_strip_whitespace=True, use_enum_values=True)

    @field_validator("name")
    @classmethod
    def validate_optional_name(cls, value: str | None) -> str | None:
        return validate_non_blank(value, "name") if value is not None else None

    @field_validator("email")
    @classmethod
    def validate_optional_email(cls, value: str | None) -> str | None:
        return validate_email_address(value) if value is not None else None


class UserResponse(UserBase):
    """Response schema for user records (excludes password_hash)."""

    id: str = Field(alias="_id")

    model_config = ConfigDict(populate_by_name=True, use_enum_values=True)
