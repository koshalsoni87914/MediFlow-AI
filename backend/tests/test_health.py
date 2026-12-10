from pathlib import Path
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import db_manager
from app.main import app, configure_spa_routes


def test_health_endpoint_not_configured(monkeypatch) -> None:
    monkeypatch.setattr(
        db_manager,
        "check_health",
        AsyncMock(
            return_value={
                "configured": False,
                "status": "not_configured",
                "db_name": "postgres",
                "detail": "DATABASE_URL is not set",
            }
        ),
    )

    with TestClient(app) as client:
        for path in ("/health", "/api/health"):
            response = client.get(path)
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "ok"
            assert data["service"] == "MediFlow AI"
            assert data["database"]["configured"] is False
            assert data["database"]["status"] == "not_configured"


def test_health_endpoint_connected(monkeypatch) -> None:
    monkeypatch.setattr(
        db_manager,
        "check_health",
        AsyncMock(
            return_value={
                "configured": True,
                "status": "connected",
                "db_name": "postgres",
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
        db_manager,
        "check_health",
        AsyncMock(
            return_value={
                "configured": True,
                "status": "disconnected",
                "db_name": "postgres",
                "detail": "InterfaceError",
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
    assert data["database"]["detail"] == "InterfaceError"


def test_cors_origins_parses_multiple_and_strips_trailing_slash() -> None:
    cfg = Settings(
        FRONTEND_ORIGIN=" https://mediflow-ai.vercel.app/ , http://localhost:5173/ ",
    )
    assert cfg.cors_origins == [
        "https://mediflow-ai.vercel.app",
        "http://localhost:5173",
    ]


def test_cloud_run_spa_fallback_and_api_404_guard(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>MediFlow SPA</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    spa_app = FastAPI()

    @spa_app.get("/api/ping")
    async def api_ping():
        return {"ok": True}

    configure_spa_routes(spa_app, dist_dir)

    with TestClient(spa_app) as client:
        assert client.get("/api/ping").json() == {"ok": True}
        assert client.get("/api/does-not-exist").status_code == 404
        assert "MediFlow SPA" in client.get("/").text
        assert "MediFlow SPA" in client.get("/inventory").text
        assert "MediFlow SPA" in client.get("/medicines/fac-a/med-x").text
        assert "console.log" in client.get("/assets/app.js").text
