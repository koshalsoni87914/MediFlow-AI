from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.indexes import Tables
from app.main import app
from tests.db_test_helper import make_get_db_override, query_sqlite_all, setup_acceptance_test_db
from tests.test_transfers import _login


def test_end_to_end_acceptance_flow_and_hardening_guards(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    mgr, db_path, _, _, fac_a, fac_b, fac_c, med_x = setup_acceptance_test_db(tmp_path)

    app.dependency_overrides[get_db] = make_get_db_override(mgr)
    try:
        with TestClient(app) as client:
            # 1. Health check
            health = client.get("/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

            # 2. Logins across all roles
            admin_hdr = _login(client, "admin@mediflow.ai")
            officer_hdr = _login(client, "officer@mediflow.ai")
            pharm_a_hdr = _login(client, "pharmacist@mediflow.ai")
            pharm_b_hdr = _login(client, "pharmb@mediflow.ai")

            # 3. Reference & Inventory checks (expiring_within_days anchored to reference_today)
            assert client.get("/facilities", headers=officer_hdr).json()["total"] == 3
            assert client.get("/medicines", headers=officer_hdr).json()["total"] == 1
            exp_30 = client.get("/inventory?expiring_within_days=30", headers=officer_hdr)
            assert exp_30.status_code == 200
            assert exp_30.json()["total"] == 1
            assert exp_30.json()["items"][0]["batch_no"] == "ACC-B-01"

            # 4. Run full analysis
            run_resp = client.post("/analysis/run", headers=officer_hdr)
            assert run_resp.status_code == 200
            run_data = run_resp.json()
            assert run_data["pairs_analyzed"] == 3
            assert run_data["risk_counts"]["Critical"] == 1
            assert run_data["total_expiry_risk_units"] == 30
            assert run_data["transfers_proposed"] == 1

            # 5. Dashboard & Risks (PRD Acceptance Checkboxes 1 & 2)
            dash = client.get("/dashboard", headers=officer_hdr).json()
            assert dash["critical_shortages"] == 1
            assert dash["units_at_expiry_risk"] == 30
            assert dash["pending_approvals"] == 1
            assert dash["ranked_actions"][0]["facility_id"] == fac_a.id
            assert dash["ranked_actions"][0]["days_of_cover"] == 4.0

            risks = {r["facility_id"]: r for r in client.get("/risks", headers=officer_hdr).json()["items"]}
            assert risks[fac_a.id]["level"] == "Critical"
            assert risks[fac_a.id]["days_of_cover"] == 4.0
            assert risks[fac_a.id]["usable_stock"] == 5
            assert "5" in risks[fac_a.id]["explanation"]
            assert "4.0" in risks[fac_a.id]["explanation"]

            assert risks[fac_b.id]["expiry_units"] == 30
            assert "30" in risks[fac_b.id]["explanation"]

            # 6. Medicine Detail forecast & history
            detail = client.get(f"/forecasts/{fac_a.id}/{med_x.id}", headers=officer_hdr).json()
            assert len(detail["forecast"]["daily_values"]) == 60
            assert detail["forecast"]["model"] == "moving_average_28d"
            assert len(detail["history"]) == 60

            # 7. Proposed transfer (PRD Acceptance Checkbox 3 & 5)
            transfers = client.get("/transfers", headers=officer_hdr).json()["items"]
            assert len(transfers) == 1
            tr = transfers[0]
            tid = tr["_id"]
            assert tr["from_id"] == fac_b.id
            assert tr["to_id"] == fac_a.id
            assert tr["quantity"] == 17
            assert tr["batch_lines"][0]["batch_no"] == "ACC-B-01"
            assert "17" in tr["explanation"]
            assert "ACC-B-01" in tr["explanation"]

            # 8. Procurement before approval & CSV export
            proc_a = client.get(
                f"/procurement?facility_id={fac_a.id}", headers=officer_hdr
            ).json()["items"][0]
            assert proc_a["quantity"] == 40
            assert proc_a["order_by_label"] == "Order now"

            # 9. Approve -> Dispatch -> Receive (PRD Acceptance Checkbox 4)
            assert client.post(f"/transfers/{tid}/approve", headers=officer_hdr).status_code == 200
            assert client.post(f"/transfers/{tid}/dispatch", headers=pharm_b_hdr).status_code == 200
            assert client.post(f"/transfers/{tid}/receive", headers=pharm_a_hdr).status_code == 200

            b_batches = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE facility_id = ?", (fac_b.id,)
            )
            a_batches = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE facility_id = ?", (fac_a.id,)
            )
            assert sum(b["quantity"] for b in b_batches) == 83  # 100 - 17
            assert sum(b["quantity"] for b in a_batches) == 22  # 5 + 17

            # Risk & explanation at A updated post-receipt
            risk_a_after = client.get(
                f"/risks?facility_id={fac_a.id}", headers=officer_hdr
            ).json()["items"][0]
            assert risk_a_after["level"] == "Watch"
            assert risk_a_after["days_of_cover"] == 17.0
            assert "22" in risk_a_after["explanation"]

            # 10. Hardening checks:
            # 10a. Admin delete guard on referenced facility/medicine
            assert client.delete(f"/admin/facilities/{fac_a.id}", headers=admin_hdr).status_code == 409
            assert client.delete(f"/admin/medicines/{med_x.id}", headers=admin_hdr).status_code == 409

            # 10b. Oversized CSV upload rejected with 413
            oversized = b"facility,medicine,batch_no,quantity,expiry_date\n" + (b"x" * (10 * 1024 * 1024 + 10))
            big_resp = client.post(
                "/inventory/upload",
                files={"file": ("big.csv", oversized, "text/csv")},
                headers=admin_hdr,
            )
            assert big_resp.status_code == 413

            # 10c. CSV formula-injection cell sanitization
            orig_name = fac_a.name
            assert (
                client.patch(
                    f"/admin/facilities/{fac_a.id}",
                    json={"name": '=HYPERLINK("http://evil")'},
                    headers=admin_hdr,
                ).status_code
                == 200
            )
            csv_safe = client.get("/procurement/export", headers=officer_hdr).text
            assert "'=HYPERLINK" in csv_safe
            assert (
                client.patch(
                    f"/admin/facilities/{fac_a.id}",
                    json={"name": orig_name},
                    headers=admin_hdr,
                ).status_code
                == 200
            )
    finally:
        app.dependency_overrides.clear()
