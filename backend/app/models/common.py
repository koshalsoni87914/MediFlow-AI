import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_email_address(value: str) -> str:
    """Normalize and validate an email address string."""
    normalized = value.strip().lower()
    if not EMAIL_REGEX.match(normalized):
        raise ValueError("Invalid email address format")
    return normalized


def validate_non_blank(value: str, field_name: str = "value") -> str:
    """Ensure a string is non-empty after trimming whitespace."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty")
    return cleaned


class UserRole(str, Enum):
    """Authorized user roles from the PRD."""

    DISTRICT_OFFICER = "district_officer"
    PHARMACIST = "pharmacist"
    ADMIN = "admin"


class IncomingOrderStatus(str, Enum):
    """Lifecycle states for incoming supplier orders."""

    PENDING = "pending"
    IN_TRANSIT = "in_transit"
    RECEIVED = "received"
    CANCELLED = "cancelled"


class RiskLevel(str, Enum):
    """Stockout risk classification levels."""

    CRITICAL = "Critical"
    HIGH = "High"
    WATCH = "Watch"
    OK = "OK"


class TransferStatus(str, Enum):
    """Transfer workflow states from the PRD."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    DISPATCHED = "dispatched"
    RECEIVED = "received"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class DocumentModel(BaseModel):
    """Base model for MediFlow AI database records."""

    id: str | None = Field(default=None, alias="_id")

    model_config = ConfigDict(
        populate_by_name=True,
        str_strip_whitespace=True,
        use_enum_values=True,
    )

    @field_validator("id", mode="before")
    @classmethod
    def coerce_id(cls, value: Any) -> str | None:
        """Convert identifier values to strings."""
        if value is None:
            return None
        return str(value)

    def to_record(self, *, exclude_none: bool = True, json_mode: bool = False) -> dict[str, Any]:
        """Serialize model into a column-ready dict with `id` key for SQLAlchemy."""
        mode = "json" if json_mode else "python"
        data = self.model_dump(mode=mode, exclude_none=exclude_none)
        if data.get("id") is None:
            data.pop("id", None)
        return data
