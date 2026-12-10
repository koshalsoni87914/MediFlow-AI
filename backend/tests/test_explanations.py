import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.services import explanations as exp_service
from tests.db_test_helper import make_get_db_override, setup_acceptance_test_db
from tests.test_transfers import _login


@pytest.fixture(autouse=True)
def reset_explanation_cache():
    exp_service.explanation_cache.clear()
    yield
    exp_service.explanation_cache.clear()


def _sample_risk_facts() -> dict[str, Any]:
    return {
        "facility": "Facility A",
        "medicine": "Medicine X",
        "unit": "tablets",
        "risk_level": "Critical",
        "usable_stock": 5,
        "days_of_cover": 4.0,
        "stockout_date": "2026-12-14",
        "expiry_units": 0,
    }


@pytest.mark.anyio
async def test_gemini_valid_reply_uses_configured_model_and_caches(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")

    calls: list[dict[str, Any]] = []

    class FakeAioModels:
        async def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
            calls.append({"model": model, "contents": contents, "config": config})
            return SimpleNamespace(
                text=(
                    "Facility A is at Critical risk for Medicine X with 5 tablets covering 4.0 days. "
                    "A stockout is expected on 2026-12-14 with 0 tablets at expiry risk."
                )
            )

    fake_client = SimpleNamespace(aio=SimpleNamespace(models=FakeAioModels()))
    monkeypatch.setattr(exp_service, "_create_genai_client", lambda _key: fake_client)

    facts = _sample_risk_facts()
    text1, src1 = await exp_service.generate_explanation("risk", facts)
    text2, src2 = await exp_service.generate_explanation("risk", facts)

    assert src1 == "gemini"
    assert src2 == "gemini"
    assert text1 == text2
    assert len(calls) == 1
    assert calls[0]["model"] == "gemini-2.5-flash"
    assert '"usable_stock": 5' in calls[0]["contents"]


@pytest.mark.anyio
async def test_rejects_hallucinated_numbers_and_clinical_advice(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")

    class HallucinatingModels:
        async def generate_content(self, **_kwargs) -> Any:
            # Introduces '99' which is NOT in input facts
            return SimpleNamespace(
                text="Facility A has 5 tablets covering 4.0 days and needs 99 more units soon."
            )

    monkeypatch.setattr(
        exp_service,
        "_create_genai_client",
        lambda _k: SimpleNamespace(aio=SimpleNamespace(models=HallucinatingModels())),
    )

    facts = _sample_risk_facts()
    text, src = await exp_service.generate_explanation("risk", facts)
    assert src == "template"
    assert "99" not in text
    assert "Facility A is at Critical risk" in text

    exp_service.explanation_cache.clear()

    class ClinicalModels:
        async def generate_content(self, **_kwargs) -> Any:
            return SimpleNamespace(
                text="Prescribe 5 tablets for patients at Facility A over 4.0 days."
            )

    monkeypatch.setattr(
        exp_service,
        "_create_genai_client",
        lambda _k: SimpleNamespace(aio=SimpleNamespace(models=ClinicalModels())),
    )
    text_clin, src_clin = await exp_service.generate_explanation("risk", facts)
    assert src_clin == "template"
    assert "Prescribe" not in text_clin


@pytest.mark.anyio
async def test_gemini_error_and_timeout_fall_back_to_template(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(settings, "GEMINI_TIMEOUT_SECONDS", 0.05)

    class ErrorModels:
        async def generate_content(self, **_kwargs) -> Any:
            raise RuntimeError("Upstream 503 unavailable")

    monkeypatch.setattr(
        exp_service,
        "_create_genai_client",
        lambda _k: SimpleNamespace(aio=SimpleNamespace(models=ErrorModels())),
    )
    text_err, src_err = await exp_service.generate_explanation("risk", _sample_risk_facts())
    assert src_err == "template"
    assert "Facility A" in text_err

    class SlowModels:
        async def generate_content(self, **_kwargs) -> Any:
            await asyncio.sleep(0.5)
            return SimpleNamespace(text="Too slow")

    monkeypatch.setattr(
        exp_service,
        "_create_genai_client",
        lambda _k: SimpleNamespace(aio=SimpleNamespace(models=SlowModels())),
    )
    text_to, src_to = await exp_service.generate_explanation("risk", _sample_risk_facts())
    assert src_to == "template"
    assert "2026-12-14" in text_to


def test_explanations_surfaced_on_risk_transfer_and_procurement_endpoints(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")

    class EchoFactModels:
        async def generate_content(self, *, contents: str, **_kwargs) -> Any:
            if '"from_facility"' in contents:
                return SimpleNamespace(
                    text=(
                        "Gemini transfer note: move 17 tablets of Medicine X from Facility B to Facility A "
                        "using batch ACC-B-01 across 12.0 km in 1 day arriving 2026-12-11."
                    )
                )
            if '"pack_size"' in contents:
                if '"approved_inbound_qty": 17' in contents:
                    return SimpleNamespace(
                        text=(
                            "Gemini procurement note: order 20 tablets of Medicine X for Facility A "
                            "after 17 approved inbound units and 5 usable tablets."
                        )
                    )
                return SimpleNamespace(
                    text=(
                        "Gemini procurement note: order 40 tablets of Medicine X for Facility A "
                        "with 5 usable tablets; Order now past 2026-12-04."
                    )
                )
            if '"expiry_units": 30' in contents:
                return SimpleNamespace(
                    text=(
                        "Gemini risk note: Facility B has 100 tablets of Medicine X at OK risk, "
                        "but 30 tablets are at expiry risk."
                    )
                )
            return SimpleNamespace(
                text=(
                    "Gemini risk note: Facility A is at Critical risk for Medicine X with 5 tablets "
                    "covering 4.0 days until 2026-12-14."
                )
            )

    monkeypatch.setattr(
        exp_service,
        "_create_genai_client",
        lambda _k: SimpleNamespace(aio=SimpleNamespace(models=EchoFactModels())),
    )

    mgr, _, _, _, fac_a, _, _, med_x = setup_acceptance_test_db(tmp_path)

    app.dependency_overrides[get_db] = make_get_db_override(mgr)
    try:
        with TestClient(app) as client:
            officer_hdr = _login(client, "officer@mediflow.ai")
            assert client.post("/analysis/run", headers=officer_hdr).status_code == 200

            # Risk views: GET /risks, GET /dashboard, GET /forecasts/{fac}/{med}
            risks = client.get(f"/risks?facility_id={fac_a.id}", headers=officer_hdr).json()["items"]
            assert "Gemini risk note:" in risks[0]["explanation"]
            assert "4.0 days" in risks[0]["explanation"]

            dash = client.get("/dashboard", headers=officer_hdr).json()
            assert "Gemini risk note:" in dash["ranked_actions"][0]["explanation"]

            detail = client.get(f"/forecasts/{fac_a.id}/{med_x.id}", headers=officer_hdr).json()
            assert "Gemini risk note:" in detail["risk"]["explanation"]

            # Transfer view
            transfers = client.get("/transfers", headers=officer_hdr).json()["items"]
            assert "Gemini transfer note:" in transfers[0]["explanation"]
            assert "17 tablets" in transfers[0]["explanation"]

            # Procurement view
            proc_a = client.get(
                f"/procurement?facility_id={fac_a.id}", headers=officer_hdr
            ).json()["items"]
            assert "40 tablets" in proc_a[0]["explanation"]

            # Approve transfer -> procurement explanation updates to reflect 20 tablets & 17 approved
            tid = transfers[0]["_id"]
            assert client.post(f"/transfers/{tid}/approve", headers=officer_hdr).status_code == 200
            proc_a_after = client.get(
                f"/procurement?facility_id={fac_a.id}", headers=officer_hdr
            ).json()["items"]
            assert "20 tablets" in proc_a_after[0]["explanation"]
            assert "17 approved" in proc_a_after[0]["explanation"]
    finally:
        app.dependency_overrides.clear()
