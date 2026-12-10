import asyncio
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.indexes import Tables
from app.main import app
from app.models import TransferStatus, UserDocument
from app.schemas import TransferAction
from app.services.analysis_service import run_baseline_analysis
from app.services.transfer_service import execute_transfer_action
from tests.db_test_helper import (
    make_get_db_override,
    query_sqlite_all,
    setup_acceptance_test_db,
)


def _login(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": "DemoPass123!"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_full_acceptance_transfer_flow_roles_and_double_clicks(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    mgr, db_path, _, _, fac_a, _, _, _ = setup_acceptance_test_db(tmp_path)

    app.dependency_overrides[get_db] = make_get_db_override(mgr)
    try:
        with TestClient(app) as client:
            officer_hdr = _login(client, "officer@mediflow.ai")
            pharm_a_hdr = _login(client, "pharmacist@mediflow.ai")
            pharm_b_hdr = _login(client, "pharmb@mediflow.ai")
            pharm_c_hdr = _login(client, "pharmc@mediflow.ai")

            run_resp = client.post("/analysis/run", headers=officer_hdr)
            assert run_resp.status_code == 200
            assert run_resp.json()["transfers_proposed"] == 1

            tr_officer = client.get("/transfers", headers=officer_hdr)
            assert tr_officer.status_code == 200
            assert tr_officer.json()["total"] == 1
            transfer = tr_officer.json()["items"][0]
            tid = transfer["_id"]
            assert transfer["allowed_actions"] == ["approve", "reject"]

            assert client.get("/transfers", headers=pharm_a_hdr).json()["total"] == 1
            assert client.get("/transfers", headers=pharm_b_hdr).json()["total"] == 1
            assert client.get("/transfers", headers=pharm_c_hdr).json()["total"] == 0

            assert client.post(f"/transfers/{tid}/approve", headers=pharm_a_hdr).status_code == 403
            assert client.post(f"/transfers/{tid}/reject", headers=pharm_b_hdr).status_code == 403
            assert client.post(f"/transfers/{tid}/dispatch", headers=pharm_b_hdr).status_code == 409

            appr = client.post(
                f"/transfers/{tid}/approve",
                json={"note": "Approved for urgent cover"},
                headers=officer_hdr,
            )
            assert appr.status_code == 200
            assert appr.json()["status"] == "approved"
            assert len(appr.json()["history"]) == 2
            batch_b1 = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE batch_no = ?", ("ACC-B-01",)
            )[0]
            assert batch_b1["quantity"] == 60
            assert batch_b1["reserved"] == 17

            # Double-click approve returns 409 and does NOT double-reserve
            dup_appr = client.post(f"/transfers/{tid}/approve", headers=officer_hdr)
            assert dup_appr.status_code == 409
            batch_b1 = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE batch_no = ?", ("ACC-B-01",)
            )[0]
            assert batch_b1["reserved"] == 17

            assert client.post(f"/transfers/{tid}/dispatch", headers=pharm_a_hdr).status_code == 403
            assert client.post(f"/transfers/{tid}/dispatch", headers=officer_hdr).status_code == 403

            disp = client.post(f"/transfers/{tid}/dispatch", headers=pharm_b_hdr)
            assert disp.status_code == 200
            assert disp.json()["status"] == "dispatched"
            batch_b1 = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE batch_no = ?", ("ACC-B-01",)
            )[0]
            assert batch_b1["quantity"] == 43
            assert batch_b1["reserved"] == 0

            assert client.post(f"/transfers/{tid}/dispatch", headers=pharm_b_hdr).status_code == 409
            assert client.post(f"/transfers/{tid}/cancel", headers=officer_hdr).status_code == 409

            assert client.post(f"/transfers/{tid}/receive", headers=pharm_b_hdr).status_code == 403
            assert client.post(f"/transfers/{tid}/receive", headers=officer_hdr).status_code == 403

            recv = client.post(f"/transfers/{tid}/receive", headers=pharm_a_hdr)
            assert recv.status_code == 200
            assert recv.json()["status"] == "received"
            assert len(recv.json()["history"]) == 4

            a_batches = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE facility_id = ?", (fac_a.id,)
            )
            assert sum(b["quantity"] for b in a_batches) == 22

            risks_a = client.get(f"/risks?facility_id={fac_a.id}", headers=officer_hdr).json()["items"]
            assert len(risks_a) == 1
            assert risks_a[0]["level"] == "Watch"
            assert risks_a[0]["days_of_cover"] == 17.0
            assert risks_a[0]["usable_stock"] == 22

            # Double-click receive returns 409 and does NOT double-credit A
            assert client.post(f"/transfers/{tid}/receive", headers=pharm_a_hdr).status_code == 409
            a_batches_after = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE facility_id = ?", (fac_a.id,)
            )
            assert sum(b["quantity"] for b in a_batches_after) == 22
    finally:
        app.dependency_overrides.clear()


def test_cancel_releases_reservation_and_reject_flow(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    mgr, db_path, _, _, _, _, _, _ = setup_acceptance_test_db(tmp_path)

    app.dependency_overrides[get_db] = make_get_db_override(mgr)
    try:
        with TestClient(app) as client:
            officer_hdr = _login(client, "officer@mediflow.ai")
            assert client.post("/analysis/run", headers=officer_hdr).status_code == 200
            tid = client.get("/transfers", headers=officer_hdr).json()["items"][0]["_id"]

            assert client.post(f"/transfers/{tid}/approve", headers=officer_hdr).status_code == 200
            batch_b1 = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE batch_no = ?", ("ACC-B-01",)
            )[0]
            assert batch_b1["reserved"] == 17

            cancel_resp = client.post(f"/transfers/{tid}/cancel", headers=officer_hdr)
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == "cancelled"
            batch_b1 = query_sqlite_all(
                db_path, f"SELECT * FROM {Tables.BATCHES} WHERE batch_no = ?", ("ACC-B-01",)
            )[0]
            assert batch_b1["reserved"] == 0
            assert batch_b1["quantity"] == 60

            assert client.post("/analysis/run", headers=officer_hdr).status_code == 200
            tid2 = client.get("/transfers?status=proposed", headers=officer_hdr).json()["items"][0]["_id"]
            rej = client.post(f"/transfers/{tid2}/reject", headers=officer_hdr)
            assert rej.status_code == 200
            assert rej.json()["status"] == "rejected"
            assert client.post(f"/transfers/{tid2}/approve", headers=officer_hdr).status_code == 409
    finally:
        app.dependency_overrides.clear()


@pytest.mark.anyio
async def test_concurrent_approvals_and_stock_revalidation_rollback(tmp_path: Path) -> None:
    mgr, db_path, _, ref_today, fac_a, fac_b, fac_c, med_x = setup_acceptance_test_db(tmp_path)
    setup_session = mgr.create_session()
    try:
        await run_baseline_analysis(setup_session)
        officer = UserDocument.model_validate(
            await setup_session.fetch_one(
                f"SELECT * FROM {Tables.USERS} WHERE email = %s", ("officer@mediflow.ai",)
            )
        )
        transfers = await setup_session.fetch_all(f"SELECT * FROM {Tables.TRANSFERS}")
        tid = transfers[0]["_id"]
    finally:
        await setup_session.close()

    async def _run_approve(transfer_id: str):
        sess = mgr.create_session()
        try:
            return await execute_transfer_action(sess, officer, transfer_id, TransferAction.APPROVE)
        finally:
            await sess.close()

    # 1. Concurrent approval attempts on the SAME transfer: 1 succeeds, 1 raises 409
    results = await asyncio.gather(
        _run_approve(tid),
        _run_approve(tid),
        return_exceptions=True,
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    failures = [r for r in results if isinstance(r, HTTPException)]
    assert len(successes) == 1
    assert len(failures) == 1
    assert failures[0].status_code == 409
    batch_b1 = query_sqlite_all(
        db_path, f"SELECT * FROM {Tables.BATCHES} WHERE batch_no = ?", ("ACC-B-01",)
    )[0]
    assert batch_b1["reserved"] == 17

    # 2. Concurrent competing transfers sharing one 20-unit batch (15 each -> only 1 can succeed!)
    seed_session = mgr.create_session()
    try:
        await seed_session.execute(
            f"""
            INSERT INTO {Tables.BATCHES}
                (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                "batch-shared",
                fac_c.id,
                med_x.id,
                "SHARED-01",
                20,
                0,
                date(ref_today.year + 1, 1, 1),
            ),
        )
        await seed_session.execute(
            f"""
            INSERT INTO {Tables.TRANSFERS} (
                id, from_id, to_id, medicine_id, batch_lines, quantity, status, reason, history
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                "tr-comp-1",
                fac_c.id,
                fac_a.id,
                med_x.id,
                [{"batch_id": "batch-shared", "batch_no": "SHARED-01", "quantity": 15}],
                15,
                TransferStatus.PROPOSED.value,
                "Competing 1",
                [],
            ),
        )
        await seed_session.execute(
            f"""
            INSERT INTO {Tables.TRANSFERS} (
                id, from_id, to_id, medicine_id, batch_lines, quantity, status, reason, history
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                "tr-comp-2",
                fac_c.id,
                fac_b.id,
                med_x.id,
                [{"batch_id": "batch-shared", "batch_no": "SHARED-01", "quantity": 15}],
                15,
                TransferStatus.PROPOSED.value,
                "Competing 2",
                [],
            ),
        )
    finally:
        await seed_session.close()

    comp_results = await asyncio.gather(
        _run_approve("tr-comp-1"),
        _run_approve("tr-comp-2"),
        return_exceptions=True,
    )
    comp_ok = [r for r in comp_results if not isinstance(r, Exception)]
    comp_err = [r for r in comp_results if isinstance(r, HTTPException)]
    assert len(comp_ok) == 1
    assert len(comp_err) == 1
    assert comp_err[0].status_code == 409

    shared_after = query_sqlite_all(
        db_path, f"SELECT * FROM {Tables.BATCHES} WHERE id = ?", ("batch-shared",)
    )[0]
    assert shared_after["reserved"] == 15

    failed_tid = "tr-comp-2" if comp_ok[0].id == "tr-comp-1" else "tr-comp-1"
    failed_row = query_sqlite_all(
        db_path, f"SELECT * FROM {Tables.TRANSFERS} WHERE id = ?", (failed_tid,)
    )[0]
    assert failed_row["status"] == TransferStatus.PROPOSED.value

    # 3. Stock revalidation at approval time: multi-line transfer where 2nd line lacks stock rolls back 1st line too!
    seed_session2 = mgr.create_session()
    try:
        await seed_session2.execute(
            f"""
            INSERT INTO {Tables.BATCHES}
                (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            ("b-ok-line", fac_c.id, med_x.id, "LINE-OK", 10, 0, date(ref_today.year + 1, 1, 1)),
        )
        await seed_session2.execute(
            f"""
            INSERT INTO {Tables.BATCHES}
                (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            ("b-short-line", fac_c.id, med_x.id, "LINE-SHORT", 3, 0, date(ref_today.year + 1, 1, 1)),
        )
        await seed_session2.execute(
            f"""
            INSERT INTO {Tables.TRANSFERS} (
                id, from_id, to_id, medicine_id, batch_lines, quantity, status, reason, history
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                "tr-rollback",
                fac_c.id,
                fac_a.id,
                med_x.id,
                [
                    {"batch_id": "b-ok-line", "batch_no": "LINE-OK", "quantity": 5},
                    {"batch_id": "b-short-line", "batch_no": "LINE-SHORT", "quantity": 5},
                ],
                10,
                TransferStatus.PROPOSED.value,
                "Multi-line rollback test",
                [],
            ),
        )
    finally:
        await seed_session2.close()

    with pytest.raises(HTTPException) as exc_info:
        await _run_approve("tr-rollback")
    assert exc_info.value.status_code == 409

    tr_rb_after = query_sqlite_all(
        db_path, f"SELECT * FROM {Tables.TRANSFERS} WHERE id = ?", ("tr-rollback",)
    )[0]
    b_ok_after = query_sqlite_all(
        db_path, f"SELECT * FROM {Tables.BATCHES} WHERE id = ?", ("b-ok-line",)
    )[0]
    assert tr_rb_after["status"] == TransferStatus.PROPOSED.value
    assert b_ok_after["reserved"] == 0
