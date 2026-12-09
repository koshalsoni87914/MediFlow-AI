from typing import Literal

from pydantic import BaseModel


class DatabaseHealth(BaseModel):
    """Database connectivity status reported by GET /health."""

    configured: bool
    status: Literal["connected", "disconnected", "not_configured"]
    db_name: str
    detail: str | None = None


class HealthResponse(BaseModel):
    """Service and database health response."""

    status: Literal["ok", "degraded"]
    service: str
    db_name: str
    database: DatabaseHealth
