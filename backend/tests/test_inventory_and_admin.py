import sqlite3
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.database import get_db
from app.core.indexes import Tables
from app.core.security import hash_password
from app.main import app
from app.models import UserRole
from tests.db_test_helper import (
    make_get_db_override,
    make_test_db_manager,
    query_sqlite_all,
    seed_sqlite_sync,
)


@pytest.fixture
def env_client(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    pw_hash = hash_password("DemoPass123!")
    today = date.today()

    facilities = [
        ("fac-central", "Central District Medical Store", "warehouse", 28.6139, 77.2090, 1),
        ("fac-metro", "Metro General Hospital", "hospital", 28.6690, 77.2280, 1),
        ("fac-west", "Westgate Clinic", "clinic", 28.5980, 77.0420, 0),
        ("fac-east", "East Valley Health Center", "health_center", 28.6250, 77.3850, 1),
    ]
    medicines = [
        ("med-amox", "Amoxicillin 500mg", "capsule", "capsules", 100, 0, 7),
        ("med-pcm", "Paracetamol 500mg", "tablet", "tablets", 100, 0, 5),
        ("med-ins", "Insulin Regular 100IU/mL", "vial", "vials", 10, 1, 12),
        ("med-ors", "Oral Rehydration Salts", "sachet", "sachets", 50, 0, 5),
    ]
    users = [
        ("u-admin", "Admin User", "admin@mediflow.ai", pw_hash, UserRole.ADMIN.value, None),
        ("u-officer", "District Officer", "officer@mediflow.ai", pw_hash, UserRole.DISTRICT_OFFICER.value, None),
        ("u-pharm-metro", "Metro Pharmacist", "pharmacist@mediflow.ai", pw_hash, UserRole.PHARMACIST.value, "fac-metro"),
    ]
    batches = [
        ("batch-1", "fac-metro", "med-amox", "B-M-01", 50, 15, date(today.year + 1, 1, 15).isoformat()),
        ("batch-2", "fac-west", "med-pcm", "B-W-01", 120, 0, today.isoformat()),
    ]

    db_file = tmp_path / "inv_admin.db"
    seed_sqlite_sync(db_file, None)
    conn = sqlite3.connect(str(db_file))
    try:
        conn.executemany(
            f"INSERT INTO {Tables.FACILITIES} (id, name, type, latitude, longitude, has_cold_storage) VALUES (?, ?, ?, ?, ?, ?)",
            facilities,
        )
        conn.executemany(
            f"INSERT INTO {Tables.MEDICINES} (id, name, form, unit, pack_size, cold_chain, lead_time_days) VALUES (?, ?, ?, ?, ?, ?, ?)",
            medicines,
        )
        conn.executemany(
            f"INSERT INTO {Tables.USERS} (id, name, email, password_hash, role, facility_id) VALUES (?, ?, ?, ?, ?, ?)",
            users,
        )
        conn.executemany(
            f"INSERT INTO {Tables.BATCHES} (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date) VALUES (?, ?, ?, ?, ?, ?, ?)",
            batches,
        )
        conn.commit()
    finally:
        conn.close()

    mgr = make_test_db_manager(db_file)
    app.dependency_overrides[get_db] = make_get_db_override(mgr)
    try:
        with TestClient(app) as client:
            yield client, db_file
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
    client, db_file = env_client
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
    count_after_first = len(query_sqlite_all(db_file, f"SELECT * FROM {Tables.BATCHES}"))

    r2 = client.post(
        "/inventory/upload",
        files={"file": ("inventory_sample.csv", inv_sample, "text/csv")},
        headers=admin_hdr,
    )
    assert r2.status_code == 200
    assert r2.json()["inserted"] == 0
    assert r2.json()["updated"] == 5
    assert r2.json()["errors"] == []
    assert len(query_sqlite_all(db_file, f"SELECT * FROM {Tables.BATCHES}")) == count_after_first

    # Upload sample consumption CSV twice -> no duplicates on second upload
    c1 = client.post(
        "/consumption/upload",
        files={"file": ("consumption_sample.csv", cons_sample, "text/csv")},
        headers=admin_hdr,
    )
    assert c1.status_code == 200
    assert c1.json()["inserted"] == 5
    assert c1.json()["errors"] == []
    cons_count = len(query_sqlite_all(db_file, f"SELECT * FROM {Tables.CONSUMPTION}"))

    c2 = client.post(
        "/consumption/upload",
        files={"file": ("consumption_sample.csv", cons_sample, "text/csv")},
        headers=admin_hdr,
    )
    assert c2.status_code == 200
    assert c2.json()["inserted"] == 0
    assert c2.json()["updated"] == 5
    assert len(query_sqlite_all(db_file, f"SELECT * FROM {Tables.CONSUMPTION}")) == cons_count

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
