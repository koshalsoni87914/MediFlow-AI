from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import mongo_manager
from app.main import app


def test_health_endpoint_not_configured(monkeypatch) -> None:
    monkeypatch.setattr(
        mongo_manager,
        "check_health",
        AsyncMock(
            return_value={
                "configured": False,
                "status": "not_configured",
                "db_name": "mediflow_ai",
                "detail": "MONGODB_URI is not set",
            }
        ),
    )

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "MediFlow AI"
    assert data["database"]["configured"] is False
    assert data["database"]["status"] == "not_configured"


def test_health_endpoint_connected(monkeypatch) -> None:
    monkeypatch.setattr(
        mongo_manager,
        "check_health",
        AsyncMock(
            return_value={
                "configured": True,
                "status": "connected",
                "db_name": "mediflow_ai",
                "detail": None,
            }
        ),
    )

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["database"]["configured"] is True
    assert data["database"]["status"] == "connected"
    assert data["database"]["detail"] is None


def test_health_endpoint_disconnected(monkeypatch) -> None:
    monkeypatch.setattr(
        mongo_manager,
        "check_health",
        AsyncMock(
            return_value={
                "configured": True,
                "status": "disconnected",
                "db_name": "mediflow_ai",
                "detail": "ServerSelectionTimeoutError",
            }
        ),
    )

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["database"]["configured"] is True
    assert data["database"]["status"] == "disconnected"
    assert data["database"]["detail"] == "ServerSelectionTimeoutError"


def test_cors_origins_parses_multiple_and_strips_trailing_slash() -> None:
    cfg = Settings(
        FRONTEND_ORIGIN=" https://mediflow-ai.vercel.app/ , http://localhost:5173/ ",
    )
    assert cfg.cors_origins == [
        "https://mediflow-ai.vercel.app",
        "http://localhost:5173",
    ]
