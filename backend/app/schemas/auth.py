from pydantic import BaseModel, Field, field_validator

from app.models.common import UserRole, validate_email_address
from app.schemas.users import UserResponse


class LoginRequest(BaseModel):
    """Credentials payload for POST /auth/login."""

    email: str
    password: str = Field(min_length=1)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return validate_email_address(value)


class TokenPayload(BaseModel):
    """Decoded claims extracted from a JWT access token."""

    sub: str
    role: UserRole
    facility_id: str | None = None
    exp: int


class TokenResponse(BaseModel):
    """Authentication response returned on successful login."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse
