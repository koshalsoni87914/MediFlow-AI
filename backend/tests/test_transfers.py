import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pymongo import ReturnDocument

from app.core.config import settings
from app.core.database import get_db
from app.core.indexes import Collections
from app.core.security import hash_password
from app.main import app
from app.models import TransferStatus, UserDocument, UserRole
from app.schemas import TransferAction
from app.services.analysis_service import run_baseline_analysis
from app.services.transfer_service import execute_transfer_action
from scripts.seed import build_acceptance_dataset


def _eval_expr(doc: dict[str, Any], expr: dict[str, Any]) -> Any:
    if "$and" in expr:
        return all(_eval_expr(doc, sub) for sub in expr["$and"])
    if "$gte" in expr:
        left, right = expr["$gte"]
        return _resolve_operand(doc, left) >= _resolve_operand(doc, right)
    if "$subtract" in expr:
        a, b = expr["$subtract"]
        return _resolve_operand(doc, a) - _resolve_operand(doc, b)
    if "$add" in expr:
        return sum(_resolve_operand(doc, part) for part in expr["$add"])
    raise NotImplementedError(f"Unsupported $expr: {expr}")


def _resolve_operand(doc: dict[str, Any], operand: Any) -> Any:
    if isinstance(operand, dict):
        return _eval_expr(doc, operand)
    if isinstance(operand, str) and operand.startswith("$"):
        return doc.get(operand[1:])
    return operand


def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for k, cond in query.items():
        if k == "$or":
            if not any(_matches(doc, sub) for sub in cond):
                return False
            continue
        if k == "$and":
            if not all(_matches(doc, sub) for sub in cond):
                return False
            continue
        if k == "$expr":
            if not _eval_expr(doc, cond):
                return False
            continue
        val = doc.get(k)
        if isinstance(cond, dict):
            if "$gt" in cond and (val is None or not (val > cond["$gt"])):
                return False
            if "$gte" in cond and (val is None or not (val >= cond["$gte"])):
                return False
            if "$lte" in cond and (val is None or not (val <= cond["$lte"])):
                return False
            if "$in" in cond and val not in cond["$in"]:
                return False
        elif val != cond:
            return False
    return True


class TxCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, spec: list[tuple[str, int]]) -> "TxCursor":
        for field, direction in reversed(spec):
            self._docs.sort(key=lambda d: (d.get(field) is not None, d.get(field)), reverse=(direction < 0))
        return self

    def skip(self, count: int) -> "TxCursor":
        self._docs = self._docs[count:]
        return self

    def limit(self, n: int) -> "TxCursor":
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        docs = self._docs if length is None else self._docs[:length]
        return [deepcopy(d) for d in docs]


class TxCollection:
    def __init__(self, docs: list[dict[str, Any]] | None = None) -> None:
        self.docs: list[dict[str, Any]] = []
        for d in docs or []:
            copy_d = deepcopy(d)
            if "_id" not in copy_d or copy_d["_id"] is None:
                copy_d["_id"] = str(ObjectId())
            self.docs.append(copy_d)

    def find(self, query: dict[str, Any] | None = None, projection: dict[str, int] | None = None) -> TxCursor:
        matched = [deepcopy(d) for d in self.docs if _matches(d, query or {})]
        if projection:
            keys = {k for k, v in projection.items() if v} | {"_id"}
            matched = [{k: v for k, v in d.items() if k in keys} for d in matched]
        return TxCursor(matched)

    async def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if _matches(d, query))

    async def find_one(
        self,
        query: dict[str, Any],
        projection: dict[str, int] | None = None,
        session: Any = None,
    ) -> dict[str, Any] | None:
        for d in self.docs:
            if _matches(d, query):
                result = deepcopy(d)
                if projection:
                    keys = {k for k, v in projection.items() if v} | {"_id"}
                    result = {k: v for k, v in result.items() if k in keys}
                return result
        return None

    async def insert_one(self, doc: dict[str, Any], session: Any = None) -> MagicMock:
        copy_d = deepcopy(doc)
        if "_id" not in copy_d or copy_d["_id"] is None:
            copy_d["_id"] = str(ObjectId())
        self.docs.append(copy_d)
        res = MagicMock()
        res.inserted_id = copy_d["_id"]
        return res

    async def insert_many(self, new_docs: list[dict[str, Any]], ordered: bool = False) -> None:
        for d in new_docs:
            await self.insert_one(d)

    async def delete_many(self, query: dict[str, Any]) -> None:
        self.docs = [d for d in self.docs if not _matches(d, query)]

    async def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
        session: Any = None,
    ) -> MagicMock:
        res = MagicMock()
        for idx, d in enumerate(self.docs):
            if _matches(d, query):
                updated = deepcopy(d)
                if "$set" in update:
                    updated.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        updated[k] = updated.get(k, 0) + delta
                self.docs[idx] = updated
                res.matched_count = 1
                res.upserted_id = None
                return res
        res.matched_count = 0
        res.upserted_id = None
        return res

    async def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        return_document: ReturnDocument = ReturnDocument.AFTER,
        session: Any = None,
    ) -> dict[str, Any] | None:
        for idx, d in enumerate(self.docs):
            if _matches(d, query):
                before = deepcopy(d)
                updated = deepcopy(d)
                if "$set" in update:
                    updated.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        updated[k] = updated.get(k, 0) + delta
                if "$push" in update:
                    for k, item in update["$push"].items():
                        updated.setdefault(k, []).append(deepcopy(item))
                self.docs[idx] = updated
                return deepcopy(updated if return_document == ReturnDocument.AFTER else before)
        return None

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        for op in ops:
            filt = op._filter
            replacement = deepcopy(op._doc)
            replaced = False
            for idx, existing in enumerate(self.docs):
                if _matches(existing, filt):
                    replacement["_id"] = existing["_id"]
                    self.docs[idx] = replacement
                    replaced = True
                    break
            if not replaced:
                await self.insert_one(replacement)


class TxContext:
    def __init__(self, db: "TxDB") -> None:
        self._db = db
        self._snapshots: dict[str, list[dict[str, Any]]] | None = None

    async def __aenter__(self) -> "TxContext":
        await self._db._tx_lock.acquire()
        self._snapshots = {
            name: deepcopy(col.docs) for name, col in self._db._cols.items()
        }
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        try:
            if exc_type is not None and self._snapshots is not None:
                for name, snap in self._snapshots.items():
                    self._db._cols[name].docs = snap
        finally:
            self._db._tx_lock.release()
        return False


class TxSession:
    def __init__(self, db: "TxDB") -> None:
        self._db = db

    async def __aenter__(self) -> "TxSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False

    async def start_transaction(self) -> TxContext:
        return TxContext(self._db)


class TxClient:
    def __init__(self, db: "TxDB") -> None:
        self._db = db

    def start_session(self) -> TxSession:
        return TxSession(self._db)


class TxDB:
    def __init__(self, cols: dict[str, TxCollection]) -> None:
        self._cols = cols
        self._tx_lock = asyncio.Lock()
        self.client = TxClient(self)

    def __getitem__(self, name: str) -> TxCollection:
        return self._cols[name]


def _setup_acceptance_db():
    ref_today = date(2026, 12, 10)
    ds = build_acceptance_dataset(reference_today=ref_today)
    fac_a, fac_b, fac_c = ds.facilities
    med_x = ds.medicines[0]

    pw_hash = hash_password("DemoPass123!")
    # Add pharmacist B and pharmacist C alongside acceptance users
    users = [u.to_mongo() for u in ds.users] + [
        {
            "_id": "user-pharm-b",
            "name": "Pharmacist B",
            "email": "pharmb@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.PHARMACIST.value,
            "facility_id": fac_b.id,
        },
        {
            "_id": "user-pharm-c",
            "name": "Pharmacist C",
            "email": "pharmc@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.PHARMACIST.value,
            "facility_id": fac_c.id,
        },
    ]

    db = TxDB(
        {
            Collections.USERS: TxCollection(users),
            Collections.FACILITIES: TxCollection([f.to_mongo() for f in ds.facilities]),
            Collections.MEDICINES: TxCollection([m.to_mongo() for m in ds.medicines]),
            Collections.BATCHES: TxCollection([b.to_mongo() for b in ds.batches]),
            Collections.CONSUMPTION: TxCollection([c.to_mongo() for c in ds.consumption]),
            Collections.INCOMING_ORDERS: TxCollection([]),
            Collections.FORECASTS: TxCollection([]),
            Collections.RISKS: TxCollection([]),
            Collections.TRANSFERS: TxCollection([]),
            Collections.PROCUREMENT: TxCollection([]),
            Collections.SETTINGS: TxCollection([ds.settings.to_mongo()]),
        }
    )
    return db, ds, ref_today, fac_a, fac_b, fac_c, med_x


def _login(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": "DemoPass123!"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_full_acceptance_transfer_flow_roles_and_double_clicks(monkeypatch) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    db, _, ref_today, fac_a, fac_b, _, med_x = _setup_acceptance_db()

    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            officer_hdr = _login(client, "officer@mediflow.ai")
            pharm_a_hdr = _login(client, "pharmacist@mediflow.ai")
            pharm_b_hdr = _login(client, "pharmb@mediflow.ai")
            pharm_c_hdr = _login(client, "pharmc@mediflow.ai")

            # Run analysis -> proposes 17 units from B's earlier batch to A
            run_resp = client.post("/analysis/run", headers=officer_hdr)
            assert run_resp.status_code == 200
            assert run_resp.json()["transfers_proposed"] == 1

            # GET /transfers scoping: officer, pharm A, pharm B see it; pharm C sees 0
            tr_officer = client.get("/transfers", headers=officer_hdr)
            assert tr_officer.status_code == 200
            assert tr_officer.json()["total"] == 1
            transfer = tr_officer.json()["items"][0]
            tid = transfer["_id"]
            assert transfer["allowed_actions"] == ["approve", "reject"]

            assert client.get("/transfers", headers=pharm_a_hdr).json()["total"] == 1
            assert client.get("/transfers", headers=pharm_b_hdr).json()["total"] == 1
            assert client.get("/transfers", headers=pharm_c_hdr).json()["total"] == 0

            # Pharmacists cannot approve or reject
            assert client.post(f"/transfers/{tid}/approve", headers=pharm_a_hdr).status_code == 403
            assert client.post(f"/transfers/{tid}/reject", headers=pharm_b_hdr).status_code == 403

            # Cannot dispatch before approval
            assert client.post(f"/transfers/{tid}/dispatch", headers=pharm_b_hdr).status_code == 409

            # 1. Officer approves -> reserves 17 units on ACC-B-01
            appr = client.post(
                f"/transfers/{tid}/approve",
                json={"note": "Approved for urgent cover"},
                headers=officer_hdr,
            )
            assert appr.status_code == 200
            assert appr.json()["status"] == "approved"
            assert len(appr.json()["history"]) == 2
            batch_b1 = next(b for b in db[Collections.BATCHES].docs if b["batch_no"] == "ACC-B-01")
            assert batch_b1["quantity"] == 60
            assert batch_b1["reserved"] == 17

            # Double-click approve returns 409 and does NOT double-reserve
            dup_appr = client.post(f"/transfers/{tid}/approve", headers=officer_hdr)
            assert dup_appr.status_code == 409
            batch_b1 = next(b for b in db[Collections.BATCHES].docs if b["batch_no"] == "ACC-B-01")
            assert batch_b1["reserved"] == 17

            # Receiver pharmacist & officer cannot dispatch; only donor pharmacist B (or admin) can
            assert client.post(f"/transfers/{tid}/dispatch", headers=pharm_a_hdr).status_code == 403
            assert client.post(f"/transfers/{tid}/dispatch", headers=officer_hdr).status_code == 403

            # 2. Donor pharmacist B confirms dispatch -> deducts 17 from quantity & reserved
            disp = client.post(f"/transfers/{tid}/dispatch", headers=pharm_b_hdr)
            assert disp.status_code == 200
            assert disp.json()["status"] == "dispatched"
            batch_b1 = next(b for b in db[Collections.BATCHES].docs if b["batch_no"] == "ACC-B-01")
            assert batch_b1["quantity"] == 43
            assert batch_b1["reserved"] == 0

            # Double-click dispatch or cancel after dispatch returns 409
            assert client.post(f"/transfers/{tid}/dispatch", headers=pharm_b_hdr).status_code == 409
            assert client.post(f"/transfers/{tid}/cancel", headers=officer_hdr).status_code == 409

            # Donor pharmacist B & officer cannot receive; only receiving pharmacist A can
            assert client.post(f"/transfers/{tid}/receive", headers=pharm_b_hdr).status_code == 403
            assert client.post(f"/transfers/{tid}/receive", headers=officer_hdr).status_code == 403

            # 3. Receiving pharmacist A confirms receipt -> adds 17 to A & recalculates risks
            recv = client.post(f"/transfers/{tid}/receive", headers=pharm_a_hdr)
            assert recv.status_code == 200
            assert recv.json()["status"] == "received"
            assert len(recv.json()["history"]) == 4

            a_batches = [
                b for b in db[Collections.BATCHES].docs if b["facility_id"] == fac_a.id
            ]
            assert sum(b["quantity"] for b in a_batches) == 22

            # Risk at A recalculated from Critical (4d) -> Watch (17d cover, > 10d lead time)
            risks_a = client.get(f"/risks?facility_id={fac_a.id}", headers=officer_hdr).json()["items"]
            assert len(risks_a) == 1
            assert risks_a[0]["level"] == "Watch"
            assert risks_a[0]["days_of_cover"] == 17.0
            assert risks_a[0]["usable_stock"] == 22

            # Double-click receive returns 409 and does NOT double-credit A
            assert client.post(f"/transfers/{tid}/receive", headers=pharm_a_hdr).status_code == 409
            assert sum(b["quantity"] for b in db[Collections.BATCHES].docs if b["facility_id"] == fac_a.id) == 22
    finally:
        app.dependency_overrides.clear()


def test_cancel_releases_reservation_and_reject_flow(monkeypatch) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    db, _, _, _, _, _, _ = _setup_acceptance_db()

    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            officer_hdr = _login(client, "officer@mediflow.ai")
            assert client.post("/analysis/run", headers=officer_hdr).status_code == 200
            tid = client.get("/transfers", headers=officer_hdr).json()["items"][0]["_id"]

            # Approve then cancel releases reserved back to 0
            assert client.post(f"/transfers/{tid}/approve", headers=officer_hdr).status_code == 200
            batch_b1 = next(b for b in db[Collections.BATCHES].docs if b["batch_no"] == "ACC-B-01")
            assert batch_b1["reserved"] == 17

            cancel_resp = client.post(f"/transfers/{tid}/cancel", headers=officer_hdr)
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == "cancelled"
            batch_b1 = next(b for b in db[Collections.BATCHES].docs if b["batch_no"] == "ACC-B-01")
            assert batch_b1["reserved"] == 0
            assert batch_b1["quantity"] == 60

            # Re-run analysis creates a fresh proposal, then reject it
            assert client.post("/analysis/run", headers=officer_hdr).status_code == 200
            tid2 = client.get("/transfers?status=proposed", headers=officer_hdr).json()["items"][0]["_id"]
            rej = client.post(f"/transfers/{tid2}/reject", headers=officer_hdr)
            assert rej.status_code == 200
            assert rej.json()["status"] == "rejected"
            assert client.post(f"/transfers/{tid2}/approve", headers=officer_hdr).status_code == 409
    finally:
        app.dependency_overrides.clear()


@pytest.mark.anyio
async def test_concurrent_approvals_and_stock_revalidation_rollback() -> None:
    db, ds, ref_today, fac_a, fac_b, fac_c, med_x = _setup_acceptance_db()
    await run_baseline_analysis(db)

    officer = UserDocument.model_validate(
        await db[Collections.USERS].find_one({"email": "officer@mediflow.ai"})
    )

    # 1. Concurrent approval attempts on the SAME transfer: 1 succeeds, 1 raises 409
    tid = db[Collections.TRANSFERS].docs[0]["_id"]
    results = await asyncio.gather(
        execute_transfer_action(db, officer, tid, TransferAction.APPROVE),
        execute_transfer_action(db, officer, tid, TransferAction.APPROVE),
        return_exceptions=True,
    )
    successes = [r for r in results if not isinstance(r, Exception)]
    failures = [r for r in results if isinstance(r, HTTPException)]
    assert len(successes) == 1
    assert len(failures) == 1
    assert failures[0].status_code == 409
    batch_b1 = next(b for b in db[Collections.BATCHES].docs if b["batch_no"] == "ACC-B-01")
    assert batch_b1["reserved"] == 17

    # 2. Concurrent competing transfers sharing one 20-unit batch (15 each -> only 1 can succeed!)
    competing_batch = {
        "_id": "batch-shared",
        "facility_id": fac_c.id,
        "medicine_id": med_x.id,
        "batch_no": "SHARED-01",
        "quantity": 20,
        "reserved": 0,
        "expiry_date": datetime(ref_today.year + 1, 1, 1, tzinfo=timezone.utc),
    }
    await db[Collections.BATCHES].insert_one(competing_batch)
    tr1 = {
        "_id": "tr-comp-1",
        "from_id": fac_c.id,
        "to_id": fac_a.id,
        "medicine_id": med_x.id,
        "batch_lines": [{"batch_id": "batch-shared", "batch_no": "SHARED-01", "quantity": 15}],
        "quantity": 15,
        "status": TransferStatus.PROPOSED.value,
        "reason": "Competing 1",
        "history": [],
    }
    tr2 = {
        "_id": "tr-comp-2",
        "from_id": fac_c.id,
        "to_id": fac_b.id,
        "medicine_id": med_x.id,
        "batch_lines": [{"batch_id": "batch-shared", "batch_no": "SHARED-01", "quantity": 15}],
        "quantity": 15,
        "status": TransferStatus.PROPOSED.value,
        "reason": "Competing 2",
        "history": [],
    }
    await db[Collections.TRANSFERS].insert_many([tr1, tr2])

    comp_results = await asyncio.gather(
        execute_transfer_action(db, officer, "tr-comp-1", TransferAction.APPROVE),
        execute_transfer_action(db, officer, "tr-comp-2", TransferAction.APPROVE),
        return_exceptions=True,
    )
    comp_ok = [r for r in comp_results if not isinstance(r, Exception)]
    comp_err = [r for r in comp_results if isinstance(r, HTTPException)]
    assert len(comp_ok) == 1
    assert len(comp_err) == 1
    assert comp_err[0].status_code == 409

    shared_after = await db[Collections.BATCHES].find_one({"_id": "batch-shared"})
    assert shared_after["reserved"] == 15

    # The failed transfer rolled back cleanly to 'proposed'
    failed_tid = "tr-comp-2" if comp_ok[0].id == "tr-comp-1" else "tr-comp-1"
    failed_doc = await db[Collections.TRANSFERS].find_one({"_id": failed_tid})
    assert failed_doc["status"] == TransferStatus.PROPOSED.value

    # 3. Stock revalidation at approval time: multi-line transfer where 2nd line lacks stock rolls back 1st line too!
    b_ok = {
        "_id": "b-ok-line",
        "facility_id": fac_c.id,
        "medicine_id": med_x.id,
        "batch_no": "LINE-OK",
        "quantity": 10,
        "reserved": 0,
        "expiry_date": datetime(ref_today.year + 1, 1, 1, tzinfo=timezone.utc),
    }
    b_short = {
        "_id": "b-short-line",
        "facility_id": fac_c.id,
        "medicine_id": med_x.id,
        "batch_no": "LINE-SHORT",
        "quantity": 3,
        "reserved": 0,
        "expiry_date": datetime(ref_today.year + 1, 1, 1, tzinfo=timezone.utc),
    }
    await db[Collections.BATCHES].insert_many([b_ok, b_short])
    tr_rollback = {
        "_id": "tr-rollback",
        "from_id": fac_c.id,
        "to_id": fac_a.id,
        "medicine_id": med_x.id,
        "batch_lines": [
            {"batch_id": "b-ok-line", "batch_no": "LINE-OK", "quantity": 5},
            {"batch_id": "b-short-line", "batch_no": "LINE-SHORT", "quantity": 5},
        ],
        "quantity": 10,
        "status": TransferStatus.PROPOSED.value,
        "reason": "Multi-line rollback test",
        "history": [],
    }
    await db[Collections.TRANSFERS].insert_one(tr_rollback)

    with pytest.raises(HTTPException) as exc_info:
        await execute_transfer_action(db, officer, "tr-rollback", TransferAction.APPROVE)
    assert exc_info.value.status_code == 409

    # Transaction rolled back BOTH the transfer status AND the first batch reservation!
    tr_rb_after = await db[Collections.TRANSFERS].find_one({"_id": "tr-rollback"})
    b_ok_after = await db[Collections.BATCHES].find_one({"_id": "b-ok-line"})
    assert tr_rb_after["status"] == TransferStatus.PROPOSED.value
    assert b_ok_after["reserved"] == 0
