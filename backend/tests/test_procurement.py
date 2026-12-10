from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.services.procurement import calculate_procurement_recommendation
from app.services.risk import IncomingStockLot, StockBatchLot
from tests.db_test_helper import make_get_db_override, setup_acceptance_test_db
from tests.test_transfers import _login


def test_procurement_formula_pack_rounding_and_ignores_expiring_stock() -> None:
    today = date(2026, 12, 10)
    # lead_time=10, review=14, safety=7 -> horizon=31 days. Demand=1/day -> total required=31.
    # Batch has 60 units expiring in 10 days -> only 10 units consumed before expiry, 50 expire unused!
    # Plus incoming order of 5 units on day 5 -> effective supply = 15.
    # Deficit = 31 - 15 = 16 -> rounded up to pack_size 10 = 20 units.
    res = calculate_procurement_recommendation(
        batches=[StockBatchLot(batch_no="EXP-SOON", usable_quantity=60, expiry_date=today + timedelta(days=10))],
        daily_demand=[1.0] * 60,
        reference_today=today,
        lead_time_days=10,
        pack_size=10,
        stockout_date=today + timedelta(days=15),
        incoming_orders=[IncomingStockLot(quantity=5, expected_date=today + timedelta(days=5))],
    )
    assert res.expired_unused_qty == 50
    assert res.quantity == 20
    assert res.order_by == today + timedelta(days=5)
    assert res.is_overdue is False
    assert res.order_by_label == (today + timedelta(days=5)).isoformat()


def test_procurement_clamps_to_zero_when_covered_and_marks_overdue() -> None:
    today = date(2026, 12, 10)
    # Sufficient stock -> 0 order quantity
    covered = calculate_procurement_recommendation(
        batches=[StockBatchLot(batch_no="FULL", usable_quantity=100, expiry_date=today + timedelta(days=200))],
        daily_demand=[1.0] * 60,
        reference_today=today,
        lead_time_days=10,
        pack_size=10,
        stockout_date=None,
    )
    assert covered.quantity == 0

    # Overdue order_by (stockout in 4 days - 10 day lead time = -6 days) -> "Order now"
    overdue = calculate_procurement_recommendation(
        batches=[StockBatchLot(batch_no="LOW", usable_quantity=5, expiry_date=today + timedelta(days=120))],
        daily_demand=[1.25] * 60,
        reference_today=today,
        lead_time_days=10,
        pack_size=10,
        stockout_date=today + timedelta(days=4),
    )
    assert overdue.quantity == 40  # ceil((31*1.25 - 5)/10)*10 = ceil(33.75/10)*10 = 40
    assert overdue.order_by == today - timedelta(days=6)
    assert overdue.is_overdue is True
    assert overdue.order_by_label == "Order now"


def test_procurement_api_csv_export_and_recalculation_on_approve_cancel(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    mgr, _, _, _, fac_a, _, _, _ = setup_acceptance_test_db(tmp_path)

    app.dependency_overrides[get_db] = make_get_db_override(mgr)
    try:
        with TestClient(app) as client:
            officer_hdr = _login(client, "officer@mediflow.ai")
            pharm_hdr = _login(client, "pharmacist@mediflow.ai")

            run_resp = client.post("/analysis/run", headers=officer_hdr)
            assert run_resp.status_code == 200
            assert run_resp.json()["procurement_recommended"] == 2

            # Pharmacist cannot access procurement plan or export
            assert client.get("/procurement", headers=pharm_hdr).status_code == 403
            assert client.get("/procurement/export", headers=pharm_hdr).status_code == 403

            # Before approval: Facility A needs 40 units and is "Order now"; Facility C needs 20 units
            proc_all = client.get("/procurement", headers=officer_hdr)
            assert proc_all.status_code == 200
            assert proc_all.json()["total"] == 2

            proc_a = client.get(f"/procurement?facility_id={fac_a.id}", headers=officer_hdr).json()["items"]
            assert len(proc_a) == 1
            assert proc_a[0]["facility_id"] == fac_a.id
            assert proc_a[0]["quantity"] == 40
            assert proc_a[0]["is_overdue"] is True
            assert proc_a[0]["order_by_label"] == "Order now"

            # CSV export works and includes "Order now"
            csv_resp = client.get("/procurement/export", headers=officer_hdr)
            assert csv_resp.status_code == 200
            assert "text/csv" in csv_resp.headers["content-type"]
            csv_text = csv_resp.text
            assert "Facility A,Medicine X,40" in csv_text
            assert "Order now" in csv_text

            # Approve the 17-unit transfer from B to A -> Facility A procurement recalculates to 20 units!
            tid = client.get("/transfers", headers=officer_hdr).json()["items"][0]["_id"]
            assert client.post(f"/transfers/{tid}/approve", headers=officer_hdr).status_code == 200

            proc_after_approve = client.get(
                f"/procurement?facility_id={fac_a.id}", headers=officer_hdr
            ).json()["items"]
            assert len(proc_after_approve) == 1
            assert proc_after_approve[0]["quantity"] == 20
            assert proc_after_approve[0]["approved_inbound_qty"] == 17
            assert proc_after_approve[0]["is_overdue"] is False

            # Cancel the approved transfer -> Facility A procurement recalculates back to 40 units & "Order now"
            assert client.post(f"/transfers/{tid}/cancel", headers=officer_hdr).status_code == 200

            proc_after_cancel = client.get(
                f"/procurement?facility_id={fac_a.id}", headers=officer_hdr
            ).json()["items"]
            assert len(proc_after_cancel) == 1
            assert proc_after_cancel[0]["quantity"] == 40
            assert proc_after_cancel[0]["approved_inbound_qty"] == 0
            assert proc_after_cancel[0]["is_overdue"] is True
            assert proc_after_cancel[0]["order_by_label"] == "Order now"
    finally:
        app.dependency_overrides.clear()
