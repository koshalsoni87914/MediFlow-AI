import time
from copy import deepcopy
from datetime import date, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.indexes import Collections
from app.main import app
from app.models import RiskLevel
from app.services.analysis_service import run_baseline_analysis
from app.services.forecasting import (
    DailyConsumptionPoint,
    baseline_moving_average_forecast,
    compute_wape,
)
from app.services.risk import (
    IncomingStockLot,
    StockBatchLot,
    classify_risk_level,
    simulate_fefo_risk,
)
from scripts.seed import build_acceptance_dataset, build_demo_dataset


# ---------------------------------------------------------------------------
# Pure module unit tests
# ---------------------------------------------------------------------------


def test_baseline_moving_average_excludes_stocked_out_days() -> None:
    today = date(2026, 12, 10)
    records = []
    for offset in range(1, 31):
        d = today - timedelta(days=offset)
        # 3 days in window were stocked out with 0 dispensed
        is_oos = offset in {3, 10, 20}
        records.append(
            DailyConsumptionPoint(day=d, quantity=0.0 if is_oos else 8.0, stocked_out=is_oos)
        )

    res = baseline_moving_average_forecast(records, today)
    assert res.model == "moving_average_28d"
    assert len(res.daily_values) == 60
    assert all(v == pytest.approx(8.0) for v in res.daily_values)
    assert res.wape == pytest.approx(0.0)


def test_baseline_empty_or_all_oos_returns_zero_forecast() -> None:
    today = date(2026, 12, 10)
    empty_res = baseline_moving_average_forecast([], today)
    assert empty_res.daily_values == [0.0] * 60
    assert empty_res.wape == 0.0

    oos_only = [
        DailyConsumptionPoint(day=today - timedelta(days=i), quantity=0.0, stocked_out=True)
        for i in range(1, 15)
    ]
    oos_res = baseline_moving_average_forecast(oos_only, today)
    assert oos_res.daily_values == [0.0] * 60
    assert compute_wape([10.0, 20.0], [12.0, 18.0]) == pytest.approx(4.0 / 30.0)


def test_fefo_simulation_uses_earliest_batch_first_and_incoming_orders() -> None:
    today = date(2026, 12, 10)
    demand = [2.0] * 60

    # Batch 1 has 10 units expiring in 10 days; Batch 2 has 50 expiring in 100 days.
    # At 2/day, Batch 1 is fully consumed in 5 days -> 0 expiry risk.
    res = simulate_fefo_risk(
        [
            StockBatchLot(batch_no="LATE", usable_quantity=50, expiry_date=today + timedelta(days=100)),
            StockBatchLot(batch_no="EARLY", usable_quantity=10, expiry_date=today + timedelta(days=10)),
        ],
        demand,
        today,
        lead_time_days=10,
    )
    assert res.expiry_units == 0
    assert res.stockout_date == today + timedelta(days=30)  # 60 total / 2 per day = 30 days
    assert res.level == RiskLevel.OK

    # Incoming order arrives on day 2 (before stockout on day 3) and prevents stockout
    res_with_incoming = simulate_fefo_risk(
        [StockBatchLot(batch_no="LOW", usable_quantity=4, expiry_date=today + timedelta(days=90))],
        [2.0] * 60,
        today,
        lead_time_days=10,
        incoming_lots=[IncomingStockLot(quantity=200, expected_date=today + timedelta(days=2))],
    )
    assert res_with_incoming.stockout_date is None
    assert res_with_incoming.level == RiskLevel.OK


def test_risk_classification_first_match_rules() -> None:
    today = date(2026, 12, 10)
    assert classify_risk_level(today + timedelta(days=7), today, lead_time_days=5) == RiskLevel.CRITICAL
    assert classify_risk_level(today + timedelta(days=10), today, lead_time_days=10) == RiskLevel.HIGH
    assert classify_risk_level(today + timedelta(days=24), today, lead_time_days=10) == RiskLevel.WATCH
    assert classify_risk_level(today + timedelta(days=25), today, lead_time_days=10) == RiskLevel.OK
    assert classify_risk_level(None, today, lead_time_days=10) == RiskLevel.OK


# ---------------------------------------------------------------------------
# Lightweight in-memory DB stub for API & acceptance tests
# ---------------------------------------------------------------------------


class LocalCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, spec: list[tuple[str, int]]) -> "LocalCursor":
        for field, direction in reversed(spec):
            self._docs.sort(
                key=lambda d: (d.get(field) is not None, d.get(field)),
                reverse=(direction < 0),
            )
        return self

    def skip(self, count: int) -> "LocalCursor":
        self._docs = self._docs[count:]
        return self

    def limit(self, n: int) -> "LocalCursor":
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        docs = self._docs if length is None else self._docs[:length]
        return [deepcopy(d) for d in docs]


class LocalCollection:
    def __init__(self, docs: list[dict[str, Any]] | None = None) -> None:
        self.docs = []
        for d in docs or []:
            copy_d = deepcopy(d)
            if "_id" not in copy_d or copy_d["_id"] is None:
                copy_d["_id"] = str(ObjectId())
            self.docs.append(copy_d)

    @staticmethod
    def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
        for k, v in query.items():
            if k == "$or":
                if not any(LocalCollection._matches(doc, sub) for sub in v):
                    return False
                continue
            val = doc.get(k)
            if isinstance(v, dict):
                if "$in" in v and val not in v["$in"]:
                    return False
                if "$gt" in v and (val is None or not (val > v["$gt"])):
                    return False
            elif val != v:
                return False
        return True

    def find(self, query: dict[str, Any] | None = None, projection: dict[str, int] | None = None) -> LocalCursor:
        matched = [deepcopy(d) for d in self.docs if self._matches(d, query or {})]
        if projection:
            keys = {k for k, v in projection.items() if v} | {"_id"}
            matched = [{k: v for k, v in d.items() if k in keys} for d in matched]
        return LocalCursor(matched)

    async def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if self._matches(d, query))

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for d in self.docs:
            if self._matches(d, query):
                return deepcopy(d)
        return None

    async def insert_many(self, new_docs: list[dict[str, Any]], ordered: bool = False) -> None:
        for d in new_docs:
            copy_d = deepcopy(d)
            if "_id" not in copy_d or copy_d["_id"] is None:
                copy_d["_id"] = str(ObjectId())
            self.docs.append(copy_d)

    async def delete_many(self, query: dict[str, Any]) -> None:
        self.docs = [d for d in self.docs if not self._matches(d, query)]

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        for op in ops:
            filt = op._filter
            replacement = deepcopy(op._doc)
            replaced = False
            for idx, existing in enumerate(self.docs):
                if self._matches(existing, filt):
                    replacement["_id"] = existing["_id"]
                    self.docs[idx] = replacement
                    replaced = True
                    break
            if not replaced:
                if "_id" not in replacement or replacement["_id"] is None:
                    replacement["_id"] = str(ObjectId())
                self.docs.append(replacement)


class LocalDB:
    def __init__(self, collections: dict[str, LocalCollection]) -> None:
        self._cols = collections

    def __getitem__(self, name: str) -> LocalCollection:
        return self._cols[name]


def _make_db_from_dataset(dataset) -> LocalDB:
    return LocalDB(
        {
            Collections.USERS: LocalCollection([u.to_mongo() for u in dataset.users]),
            Collections.FACILITIES: LocalCollection([f.to_mongo() for f in dataset.facilities]),
            Collections.MEDICINES: LocalCollection([m.to_mongo() for m in dataset.medicines]),
            Collections.BATCHES: LocalCollection([b.to_mongo() for b in dataset.batches]),
            Collections.CONSUMPTION: LocalCollection([c.to_mongo() for c in dataset.consumption]),
            Collections.INCOMING_ORDERS: LocalCollection([o.to_mongo() for o in dataset.incoming_orders]),
            Collections.FORECASTS: LocalCollection([]),
            Collections.RISKS: LocalCollection([]),
            Collections.TRANSFERS: LocalCollection([]),
            Collections.PROCUREMENT: LocalCollection([]),
            Collections.SETTINGS: LocalCollection([dataset.settings.to_mongo()]),
        }
    )


def test_acceptance_scenario_end_to_end_via_api(monkeypatch) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    ref_today = date(2026, 12, 10)
    ds = build_acceptance_dataset(reference_today=ref_today)
    db = _make_db_from_dataset(ds)

    fac_a, fac_b, fac_c = ds.facilities
    med_x = ds.medicines[0]

    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            officer_tok = client.post(
                "/auth/login",
                json={"email": "officer@mediflow.ai", "password": "DemoPass123!"},
            ).json()["access_token"]
            pharm_tok = client.post(
                "/auth/login",
                json={"email": "pharmacist@mediflow.ai", "password": "DemoPass123!"},
            ).json()["access_token"]

            officer_hdr = {"Authorization": f"Bearer {officer_tok}"}
            pharm_hdr = {"Authorization": f"Bearer {pharm_tok}"}

            # Pharmacist cannot trigger analysis
            assert client.post("/analysis/run", headers=pharm_hdr).status_code == 403

            # District officer runs analysis
            run_resp = client.post("/analysis/run", headers=officer_hdr)
            assert run_resp.status_code == 200
            run_data = run_resp.json()
            assert run_data["reference_today"] == ref_today.isoformat()
            assert run_data["pairs_analyzed"] == 3
            assert run_data["risk_counts"]["Critical"] == 1
            assert run_data["total_expiry_risk_units"] == 30

            # GET /risks matches PRD acceptance test exactly
            risks_resp = client.get("/risks", headers=officer_hdr)
            assert risks_resp.status_code == 200
            risks_by_fac = {item["facility_id"]: item for item in risks_resp.json()["items"]}

            risk_a = risks_by_fac[fac_a.id]
            assert risk_a["level"] == "Critical"
            assert risk_a["days_of_cover"] == 4.0
            assert risk_a["stockout_date"] == (ref_today + timedelta(days=4)).isoformat()
            assert risk_a["expiry_units"] == 0

            risk_b = risks_by_fac[fac_b.id]
            assert risk_b["level"] == "OK"
            assert risk_b["expiry_units"] == 30
            assert risk_b["usable_stock"] == 100

            risk_c = risks_by_fac[fac_c.id]
            assert risk_c["level"] == "Watch"
            assert risk_c["days_of_cover"] == 20.0
            assert risk_c["expiry_units"] == 0
            assert risk_c["usable_stock"] == 20

            # GET /forecasts/{facility}/{medicine} for A
            fc_a = client.get(f"/forecasts/{fac_a.id}/{med_x.id}", headers=officer_hdr)
            assert fc_a.status_code == 200
            fc_data = fc_a.json()
            assert fc_data["forecast"]["model"] == "moving_average_28d"
            assert len(fc_data["forecast"]["daily_values"]) == 60
            assert all(v == pytest.approx(1.25) for v in fc_data["forecast"]["daily_values"])
            assert len(fc_data["history"]) == 60
            assert fc_data["usable_stock"] == 5
            assert len(fc_data["batches"]) == 1

            # GET /dashboard returns counts, last_run_at, and ranked actions
            dash_resp = client.get("/dashboard", headers=officer_hdr)
            assert dash_resp.status_code == 200
            dash = dash_resp.json()
            assert dash["critical_shortages"] == 1
            assert dash["units_at_expiry_risk"] == 30
            assert dash["pending_approvals"] == 1
            assert dash["last_run_id"] == run_data["run_id"]
            assert dash["last_run_at"] is not None
            assert len(dash["ranked_actions"]) == 3
            assert dash["ranked_actions"][0]["facility_id"] == fac_a.id
            assert dash["ranked_actions"][0]["level"] == "Critical"

            # GET /inventory includes days_of_cover and risk_level
            inv_resp = client.get("/inventory", headers=officer_hdr)
            assert inv_resp.status_code == 200
            inv_by_batch = {item["batch_no"]: item for item in inv_resp.json()["items"]}
            assert inv_by_batch["ACC-A-01"]["risk_level"] == "Critical"
            assert inv_by_batch["ACC-A-01"]["days_of_cover"] == 4.0
            assert inv_by_batch["ACC-B-01"]["risk_level"] == "OK"
            assert inv_by_batch["ACC-B-01"]["expiry_risk_units"] == 30

            # Pharmacist scoping on risks, forecasts, and dashboard
            pharm_risks = client.get("/risks", headers=pharm_hdr)
            assert pharm_risks.status_code == 200
            assert pharm_risks.json()["total"] == 1
            assert pharm_risks.json()["items"][0]["facility_id"] == fac_a.id
            assert client.get(f"/forecasts/{fac_a.id}/{med_x.id}", headers=pharm_hdr).status_code == 200
            assert client.get(f"/forecasts/{fac_b.id}/{med_x.id}", headers=pharm_hdr).status_code == 403

            pharm_dash = client.get("/dashboard", headers=pharm_hdr)
            assert pharm_dash.status_code == 200
            assert pharm_dash.json()["critical_shortages"] == 1
            assert pharm_dash.json()["units_at_expiry_risk"] == 0
            assert len(pharm_dash.json()["ranked_actions"]) == 1
    finally:
        app.dependency_overrides.clear()


@pytest.mark.anyio
async def test_demo_dataset_baseline_analysis_completes_fast() -> None:
    ds = build_demo_dataset(reference_today=date(2026, 12, 10))
    db = _make_db_from_dataset(ds)

    t0 = time.perf_counter()
    summary = await run_baseline_analysis(db)
    elapsed = time.perf_counter() - t0

    assert summary.pairs_analyzed == 8 * 30
    assert summary.risk_counts["Critical"] > 0
    assert summary.total_expiry_risk_units > 0
    assert elapsed < 10.0
