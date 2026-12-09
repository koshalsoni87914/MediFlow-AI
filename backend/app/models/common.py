import re
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any

from bson import ObjectId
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


def _convert_dates_for_mongo(obj: Any) -> Any:
    """Recursively convert datetime.date values into UTC datetime.datetime for PyMongo."""
    if isinstance(obj, datetime):
        return obj
    if isinstance(obj, date):
        return datetime(obj.year, obj.month, obj.day, tzinfo=timezone.utc)
    if isinstance(obj, list):
        return [_convert_dates_for_mongo(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _convert_dates_for_mongo(v) for k, v in obj.items()}
    return obj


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


class MongoDocument(BaseModel):
    """Base model for MongoDB collection documents."""

    id: str | None = Field(default=None, alias="_id")

    model_config = ConfigDict(
        populate_by_name=True,
        str_strip_whitespace=True,
        use_enum_values=True,
    )

    @field_validator("id", mode="before")
    @classmethod
    def coerce_object_id(cls, value: Any) -> str | None:
        """Convert ObjectId instances to strings."""
        if value is None:
            return None
        if isinstance(value, ObjectId):
            return str(value)
        return str(value)

    def to_mongo(self, *, exclude_none: bool = True) -> dict[str, Any]:
        """Serialize model into a PyMongo-safe dictionary."""
        data = self.model_dump(by_alias=True, exclude_none=exclude_none)
        if data.get("_id") is None:
            data.pop("_id", None)
        return _convert_dates_for_mongo(data)
