import re
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.config import settings
from app.core.database import get_db
from app.core.indexes import Collections
from app.core.security import hash_password
from app.main import app
from app.models import UserRole


def _eval_expr(doc: dict[str, Any], expr: dict[str, Any]) -> Any:
    if "$and" in expr:
        return all(_eval_expr(doc, sub) for sub in expr["$and"])
    if "$gte" in expr:
        left, right = expr["$gte"]
        return _resolve_operand(doc, left) >= _resolve_operand(doc, right)
    if "$add" in expr:
        return sum(_resolve_operand(doc, part) for part in expr["$add"])
    raise NotImplementedError(f"Unsupported $expr: {expr}")


def _resolve_operand(doc: dict[str, Any], operand: Any) -> Any:
    if isinstance(operand, dict):
        return _eval_expr(doc, operand)
    if isinstance(operand, str) and operand.startswith("$"):
        return doc.get(operand[1:])
    return operand


def _matches_filter(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, cond in query.items():
        if key == "$or":
            if not any(_matches_filter(doc, sub) for sub in cond):
                return False
            continue
        if key == "$expr":
            if not _eval_expr(doc, cond):
                return False
            continue

        val = doc.get(key)
        if isinstance(cond, dict):
            if "$regex" in cond:
                flags = re.IGNORECASE if "i" in cond.get("$options", "") else 0
                if val is None or re.search(cond["$regex"], str(val), flags) is None:
                    return False
            if "$in" in cond and val not in cond["$in"]:
                return False
            if "$gt" in cond and (val is None or not (val > cond["$gt"])):
                return False
            if "$lte" in cond and (val is None or not (val <= cond["$lte"])):
                return False
        else:
            if val != cond:
                return False
    return True


class InMemoryCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, sort_spec: list[tuple[str, int]]) -> "InMemoryCursor":
        for field, direction in reversed(sort_spec):
            self._docs.sort(key=lambda d: d.get(field), reverse=(direction < 0))
        return self

    def skip(self, count: int) -> "InMemoryCursor":
        self._docs = self._docs[count:]
        return self

    def limit(self, count: int) -> "InMemoryCursor":
        self._docs = self._docs[:count]
        return self

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        docs = self._docs if length is None else self._docs[:length]
        return [deepcopy(d) for d in docs]


class InMemoryCollection:
    def __init__(self, initial: list[dict[str, Any]] | None = None, unique_keys: list[tuple[str, ...]] | None = None) -> None:
        self.docs: list[dict[str, Any]] = [deepcopy(d) for d in (initial or [])]
        self.unique_keys = unique_keys or []

    def _check_unique(self, candidate: dict[str, Any], ignore_id: Any = None) -> None:
        for key_fields in self.unique_keys:
            for existing in self.docs:
                if ignore_id is not None and existing.get("_id") == ignore_id:
                    continue
                if all(existing.get(f) == candidate.get(f) for f in key_fields):
                    raise DuplicateKeyError(f"Duplicate key on {key_fields}")

    def find(self, query: dict[str, Any] | None = None, projection: dict[str, int] | None = None) -> InMemoryCursor:
        matched = [deepcopy(d) for d in self.docs if _matches_filter(d, query or {})]
        if projection:
            include_keys = {k for k, v in projection.items() if v}
            include_keys.add("_id")
            matched = [{k: v for k, v in d.items() if k in include_keys} for d in matched]
        return InMemoryCursor(matched)

    async def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for d in self.docs if _matches_filter(d, query))

    async def find_one(self, query: dict[str, Any], projection: dict[str, int] | None = None) -> dict[str, Any] | None:
        for d in self.docs:
            if _matches_filter(d, query):
                result = deepcopy(d)
                if projection:
                    include_keys = {k for k, v in projection.items() if v}
                    include_keys.add("_id")
                    result = {k: v for k, v in result.items() if k in include_keys}
                return result
        return None

    async def insert_one(self, doc: dict[str, Any]) -> MagicMock:
        new_doc = deepcopy(doc)
        if "_id" not in new_doc or new_doc["_id"] is None:
            new_doc["_id"] = str(ObjectId())
        self._check_unique(new_doc)
        self.docs.append(new_doc)
        res = MagicMock()
        res.inserted_id = new_doc["_id"]
        return res

    async def update_one(self, query: dict[str, Any], update: dict[str, Any], upsert: bool = False) -> MagicMock:
        res = MagicMock()
        for idx, doc in enumerate(self.docs):
            if _matches_filter(doc, query):
                updated = deepcopy(doc)
                if "$set" in update:
                    updated.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        updated[k] = updated.get(k, 0) + delta
                self._check_unique(updated, ignore_id=doc.get("_id"))
                self.docs[idx] = updated
                res.upserted_id = None
                res.matched_count = 1
                return res

        res.matched_count = 0
        if upsert:
            new_doc = {k: v for k, v in query.items() if not k.startswith("$") and not isinstance(v, dict)}
            if "$setOnInsert" in update:
                new_doc.update(deepcopy(update["$setOnInsert"]))
            if "$set" in update:
                new_doc.update(deepcopy(update["$set"]))
            new_doc["_id"] = str(ObjectId())
            self._check_unique(new_doc)
            self.docs.append(new_doc)
            res.upserted_id = new_doc["_id"]
        else:
            res.upserted_id = None
        return res

    async def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        return_document: ReturnDocument = ReturnDocument.AFTER,
    ) -> dict[str, Any] | None:
        for idx, doc in enumerate(self.docs):
            if _matches_filter(doc, query):
                before = deepcopy(doc)
                updated = deepcopy(doc)
                if "$set" in update:
                    updated.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, delta in update["$inc"].items():
                        updated[k] = updated.get(k, 0) + delta
                self._check_unique(updated, ignore_id=doc.get("_id"))
                self.docs[idx] = updated
                return deepcopy(updated if return_document == ReturnDocument.AFTER else before)
        return None

    async def delete_one(self, query: dict[str, Any]) -> MagicMock:
        res = MagicMock()
        for idx, doc in enumerate(self.docs):
            if _matches_filter(doc, query):
                del self.docs[idx]
                res.deleted_count = 1
                return res
        res.deleted_count = 0
        return res


class InMemoryDB:
    def __init__(self, collections: dict[str, InMemoryCollection]) -> None:
        self._collections = collections

    def __getitem__(self, name: str) -> InMemoryCollection:
        return self._collections[name]


@pytest.fixture
def env_client(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    pw_hash = hash_password("DemoPass123!")
    today = date.today()

    facilities = [
        {
            "_id": "fac-central",
            "name": "Central District Medical Store",
            "type": "warehouse",
            "latitude": 28.6139,
            "longitude": 77.2090,
            "has_cold_storage": True,
        },
        {
            "_id": "fac-metro",
            "name": "Metro General Hospital",
            "type": "hospital",
            "latitude": 28.6690,
            "longitude": 77.2280,
            "has_cold_storage": True,
        },
        {
            "_id": "fac-west",
            "name": "Westgate Clinic",
            "type": "clinic",
            "latitude": 28.5980,
            "longitude": 77.0420,
            "has_cold_storage": False,
        },
        {
            "_id": "fac-east",
            "name": "East Valley Health Center",
            "type": "health_center",
            "latitude": 28.6250,
            "longitude": 77.3850,
            "has_cold_storage": True,
        },
    ]
    medicines = [
        {
            "_id": "med-amox",
            "name": "Amoxicillin 500mg",
            "form": "capsule",
            "unit": "capsules",
            "pack_size": 100,
            "cold_chain": False,
            "lead_time_days": 7,
        },
        {
            "_id": "med-pcm",
            "name": "Paracetamol 500mg",
            "form": "tablet",
            "unit": "tablets",
            "pack_size": 100,
            "cold_chain": False,
            "lead_time_days": 5,
        },
        {
            "_id": "med-ins",
            "name": "Insulin Regular 100IU/mL",
            "form": "vial",
            "unit": "vials",
            "pack_size": 10,
            "cold_chain": True,
            "lead_time_days": 12,
        },
        {
            "_id": "med-ors",
            "name": "Oral Rehydration Salts",
            "form": "sachet",
            "unit": "sachets",
            "pack_size": 50,
            "cold_chain": False,
            "lead_time_days": 5,
        },
    ]
    users = [
        {
            "_id": "u-admin",
            "name": "Admin User",
            "email": "admin@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.ADMIN.value,
            "facility_id": None,
        },
        {
            "_id": "u-officer",
            "name": "District Officer",
            "email": "officer@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.DISTRICT_OFFICER.value,
            "facility_id": None,
        },
        {
            "_id": "u-pharm-metro",
            "name": "Metro Pharmacist",
            "email": "pharmacist@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.PHARMACIST.value,
            "facility_id": "fac-metro",
        },
    ]
    batches = [
        {
            "_id": "batch-1",
            "facility_id": "fac-metro",
            "medicine_id": "med-amox",
            "batch_no": "B-M-01",
            "quantity": 50,
            "reserved": 15,
            "expiry_date": datetime(today.year + 1, 1, 15, tzinfo=timezone.utc),
        },
        {
            "_id": "batch-2",
            "facility_id": "fac-west",
            "medicine_id": "med-pcm",
            "batch_no": "B-W-01",
            "quantity": 120,
            "reserved": 0,
            "expiry_date": datetime(today.year, today.month, today.day, tzinfo=timezone.utc),
        },
    ]

    db = InMemoryDB(
        {
            Collections.USERS: InMemoryCollection(users, unique_keys=[("email",)]),
            Collections.FACILITIES: InMemoryCollection(facilities, unique_keys=[("name",)]),
            Collections.MEDICINES: InMemoryCollection(medicines, unique_keys=[("name",)]),
            Collections.BATCHES: InMemoryCollection(
                batches, unique_keys=[("facility_id", "medicine_id", "batch_no")]
            ),
            Collections.CONSUMPTION: InMemoryCollection(
                [], unique_keys=[("facility_id", "medicine_id", "date")]
            ),
            Collections.RISKS: InMemoryCollection([]),
            Collections.SETTINGS: InMemoryCollection([]),
        }
    )

    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            yield client, db
    finally:
        app.dependency_overrides.clear()


def _auth_header(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"email": email, "password": "DemoPass123!"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_reference_and_inventory_filtering_pagination_and_scoping(env_client) -> None:
    client, _ = env_client
    officer_hdr = _auth_header(client, "officer@mediflow.ai")
    pharm_hdr = _auth_header(client, "pharmacist@mediflow.ai")

    # Facilities filter + pagination
    fac_resp = client.get("/facilities?has_cold_storage=true&page=1&page_size=2", headers=officer_hdr)
    assert fac_resp.status_code == 200
    fac_data = fac_resp.json()
    assert fac_data["total"] == 3
    assert fac_data["pages"] == 2
    assert len(fac_data["items"]) == 2

    # Medicines search + cold_chain filter
    med_resp = client.get("/medicines?cold_chain=true&search=insulin", headers=officer_hdr)
    assert med_resp.status_code == 200
    assert med_resp.json()["total"] == 1
    assert med_resp.json()["items"][0]["name"] == "Insulin Regular 100IU/mL"

    # Inventory: officer sees all 2 batches
    inv_all = client.get("/inventory", headers=officer_hdr)
    assert inv_all.status_code == 200
    assert inv_all.json()["total"] == 2

    # Inventory: pharmacist automatically scoped to own facility (fac-metro)
    inv_pharm = client.get("/inventory", headers=pharm_hdr)
    assert inv_pharm.status_code == 200
    assert inv_pharm.json()["total"] == 1
    assert inv_pharm.json()["items"][0]["facility_id"] == "fac-metro"
    assert inv_pharm.json()["items"][0]["available"] == 35

    # Pharmacist cannot filter for another facility
    forbidden = client.get("/inventory?facility_id=fac-west", headers=pharm_hdr)
    assert forbidden.status_code == 403


def test_pharmacist_stock_update_is_atomic_and_enforces_scope(env_client) -> None:
    client, _ = env_client
    pharm_hdr = _auth_header(client, "pharmacist@mediflow.ai")
    officer_hdr = _auth_header(client, "officer@mediflow.ai")

    # District officer cannot edit stock
    officer_try = client.patch("/inventory/batch-1", json={"quantity": 80}, headers=officer_hdr)
    assert officer_try.status_code == 403

    # Pharmacist cannot edit another facility's batch
    other_try = client.patch("/inventory/batch-2", json={"quantity": 80}, headers=pharm_hdr)
    assert other_try.status_code == 403

    # Cannot drop quantity below reserved (15)
    below_reserved = client.patch("/inventory/batch-1", json={"quantity": 10}, headers=pharm_hdr)
    assert below_reserved.status_code == 409

    # Delta making quantity < reserved also fails cleanly
    bad_delta = client.patch("/inventory/batch-1", json={"quantity_delta": -40}, headers=pharm_hdr)
    assert bad_delta.status_code == 409

    # Valid delta succeeds
    ok_delta = client.patch("/inventory/batch-1", json={"quantity_delta": 25}, headers=pharm_hdr)
    assert ok_delta.status_code == 200
    assert ok_delta.json()["quantity"] == 75

    # Pharmacist can create a batch for own facility, forbidden for other
    create_ok = client.post(
        "/inventory",
        json={
            "facility_id": "fac-metro",
            "medicine_id": "med-pcm",
            "batch_no": "B-M-NEW",
            "quantity": 100,
            "reserved": 0,
            "expiry_date": "2027-08-01",
        },
        headers=pharm_hdr,
    )
    assert create_ok.status_code == 201

    create_other = client.post(
        "/inventory",
        json={
            "facility_id": "fac-west",
            "medicine_id": "med-pcm",
            "batch_no": "B-W-NEW",
            "quantity": 100,
            "reserved": 0,
            "expiry_date": "2027-08-01",
        },
        headers=pharm_hdr,
    )
    assert create_other.status_code == 403


def test_csv_uploads_validation_idempotency_and_sample_files(env_client) -> None:
    client, db = env_client
    admin_hdr = _auth_header(client, "admin@mediflow.ai")
    pharm_hdr = _auth_header(client, "pharmacist@mediflow.ai")

    repo_root = Path(__file__).resolve().parents[2]
    inv_sample = (repo_root / "docs" / "samples" / "inventory_sample.csv").read_bytes()
    cons_sample = (repo_root / "docs" / "samples" / "consumption_sample.csv").read_bytes()

    # Upload sample inventory CSV twice -> no duplicates on second upload
    r1 = client.post(
        "/inventory/upload",
        files={"file": ("inventory_sample.csv", inv_sample, "text/csv")},
        headers=admin_hdr,
    )
    assert r1.status_code == 200
    assert r1.json()["inserted"] == 5
    assert r1.json()["errors"] == []
    count_after_first = len(db[Collections.BATCHES].docs)

    r2 = client.post(
        "/inventory/upload",
        files={"file": ("inventory_sample.csv", inv_sample, "text/csv")},
        headers=admin_hdr,
    )
    assert r2.status_code == 200
    assert r2.json()["inserted"] == 0
    assert r2.json()["updated"] == 5
    assert r2.json()["errors"] == []
    assert len(db[Collections.BATCHES].docs) == count_after_first

    # Upload sample consumption CSV twice -> no duplicates on second upload
    c1 = client.post(
        "/consumption/upload",
        files={"file": ("consumption_sample.csv", cons_sample, "text/csv")},
        headers=admin_hdr,
    )
    assert c1.status_code == 200
    assert c1.json()["inserted"] == 5
    assert c1.json()["errors"] == []
    cons_count = len(db[Collections.CONSUMPTION].docs)

    c2 = client.post(
        "/consumption/upload",
        files={"file": ("consumption_sample.csv", cons_sample, "text/csv")},
        headers=admin_hdr,
    )
    assert c2.status_code == 200
    assert c2.json()["inserted"] == 0
    assert c2.json()["updated"] == 5
    assert len(db[Collections.CONSUMPTION].docs) == cons_count

    # Row-level validation errors + pharmacist facility restriction
    mixed_inv_csv = (
        "facility,medicine,batch_no,quantity,expiry_date\n"
        "Metro General Hospital,Amoxicillin 500mg,B-M-01,10,2027-05-01\n"   # row 2: qty 10 < reserved 15
        "Westgate Clinic,Amoxicillin 500mg,B-W-99,50,2027-05-01\n"          # row 3: wrong facility for pharmacist
        "Metro General Hospital,Unknown Med,B-M-99,50,2027-05-01\n"         # row 4: unknown medicine
        "Metro General Hospital,Paracetamol 500mg,B-M-02,-5,2027-05-01\n"   # row 5: negative quantity
        "Metro General Hospital,Paracetamol 500mg,B-M-03,40,not-a-date\n"   # row 6: bad date
        "Metro General Hospital,Paracetamol 500mg,B-M-04,75,2027-10-01\n"   # row 7: valid!
    ).encode("utf-8")

    err_resp = client.post(
        "/inventory/upload",
        files={"file": ("mixed.csv", mixed_inv_csv, "text/csv")},
        headers=pharm_hdr,
    )
    assert err_resp.status_code == 200
    payload = err_resp.json()
    assert payload["total_rows"] == 6
    assert payload["inserted"] == 1
    assert payload["skipped"] == 5
    assert [e["row"] for e in payload["errors"]] == [2, 3, 4, 5, 6]

    # Missing required columns rejected with 400
    bad_header = client.post(
        "/consumption/upload",
        files={"file": ("bad.csv", b"facility,date\nMetro General Hospital,2026-12-01\n", "text/csv")},
        headers=admin_hdr,
    )
    assert bad_header.status_code == 400


def test_admin_crud_endpoints_and_permissions(env_client) -> None:
    client, _ = env_client
    admin_hdr = _auth_header(client, "admin@mediflow.ai")
    officer_hdr = _auth_header(client, "officer@mediflow.ai")
    pharm_hdr = _auth_header(client, "pharmacist@mediflow.ai")

    # Non-admins forbidden
    for hdr in (officer_hdr, pharm_hdr):
        assert client.get("/admin/users", headers=hdr).status_code == 403
        assert client.get("/admin/settings", headers=hdr).status_code == 403
        assert client.post(
            "/admin/facilities",
            json={"name": "X", "type": "clinic", "latitude": 1.0, "longitude": 1.0},
            headers=hdr,
        ).status_code == 403

    # Admin users CRUD
    new_user = client.post(
        "/admin/users",
        json={
            "name": "East Pharmacist",
            "email": "east@mediflow.ai",
            "role": "pharmacist",
            "facility_id": "fac-east",
            "password": "StrongPassword1!",
        },
        headers=admin_hdr,
    )
    assert new_user.status_code == 201
    uid = new_user.json()["_id"]
    assert "password_hash" not in new_user.json()

    # Duplicate email returns 409
    dup_user = client.post(
        "/admin/users",
        json={
            "name": "Dup",
            "email": "east@mediflow.ai",
            "role": "district_officer",
            "password": "StrongPassword1!",
        },
        headers=admin_hdr,
    )
    assert dup_user.status_code == 409

    upd_user = client.patch(f"/admin/users/{uid}", json={"name": "East Lead"}, headers=admin_hdr)
    assert upd_user.status_code == 200
    assert upd_user.json()["name"] == "East Lead"

    assert client.delete(f"/admin/users/{uid}", headers=admin_hdr).status_code == 204
    assert client.delete("/admin/users/u-admin", headers=admin_hdr).status_code == 400

    # Admin facilities CRUD
    new_fac = client.post(
        "/admin/facilities",
        json={
            "name": "North Clinic",
            "type": "clinic",
            "latitude": 28.75,
            "longitude": 77.21,
            "has_cold_storage": False,
        },
        headers=admin_hdr,
    )
    assert new_fac.status_code == 201
    fid = new_fac.json()["_id"]
    assert client.patch(f"/admin/facilities/{fid}", json={"has_cold_storage": True}, headers=admin_hdr).json()["has_cold_storage"] is True
    assert client.delete(f"/admin/facilities/{fid}", headers=admin_hdr).status_code == 204

    # Admin medicines CRUD
    new_med = client.post(
        "/admin/medicines",
        json={
            "name": "Zinc 20mg",
            "form": "tablet",
            "unit": "tablets",
            "pack_size": 100,
            "cold_chain": False,
            "lead_time_days": 6,
        },
        headers=admin_hdr,
    )
    assert new_med.status_code == 201
    mid = new_med.json()["_id"]
    assert client.patch(f"/admin/medicines/{mid}", json={"lead_time_days": 8}, headers=admin_hdr).json()["lead_time_days"] == 8
    assert client.delete(f"/admin/medicines/{mid}", headers=admin_hdr).status_code == 204

    # Admin settings get & update
    get_set = client.get("/admin/settings", headers=admin_hdr)
    assert get_set.status_code == 200
    assert get_set.json()["safety_days"] == 7

    put_set = client.put("/admin/settings", json={"safety_days": 10, "max_distance_km": 120.0}, headers=admin_hdr)
    assert put_set.status_code == 200
    assert put_set.json()["safety_days"] == 10
    assert put_set.json()["max_distance_km"] == 120.0
