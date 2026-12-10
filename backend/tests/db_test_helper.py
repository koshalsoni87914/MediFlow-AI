from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.core.database import DatabaseManager, DatabaseSession
from app.core.indexes import Tables, generate_id
from app.core.security import hash_password
from app.db.tables import SCHEMA_STATEMENTS
from app.models import UserDocument, UserRole
from scripts.seed import SeedDataset, build_acceptance_dataset


def seed_sqlite_sync(
    db_path: Path,
    dataset: SeedDataset | None = None,
    *,
    extra_users: list[UserDocument] = (),
    extra_transfers: list[dict[str, Any]] = (),
) -> None:
    """Create schema and synchronously populate a SQLite test database file."""
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        for stmt in SCHEMA_STATEMENTS:
            cur.execute(stmt)

        if dataset is not None:
            cfg = dataset.settings
            cur.execute(
                f"""
                INSERT INTO {Tables.SETTINGS} (
                    id, safety_days, max_distance_km, min_shelf_life_days,
                    review_days, donor_surplus_horizon_days, critical_days, watch_buffer_days
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cfg.id or generate_id(),
                    cfg.safety_days,
                    cfg.max_distance_km,
                    cfg.min_shelf_life_days,
                    cfg.review_days,
                    cfg.donor_surplus_horizon_days,
                    cfg.critical_days,
                    cfg.watch_buffer_days,
                ),
            )

            all_users = [*dataset.users, *extra_users]
            cur.executemany(
                f"""
                INSERT INTO {Tables.USERS} (id, name, email, password_hash, role, facility_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (u.id or generate_id(), u.name, u.email, u.password_hash, u.role, u.facility_id)
                    for u in all_users
                ],
            )
            cur.executemany(
                f"""
                INSERT INTO {Tables.FACILITIES} (id, name, type, latitude, longitude, has_cold_storage)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        f.id or generate_id(),
                        f.name,
                        f.type,
                        f.latitude,
                        f.longitude,
                        1 if f.has_cold_storage else 0,
                    )
                    for f in dataset.facilities
                ],
            )
            cur.executemany(
                f"""
                INSERT INTO {Tables.MEDICINES}
                    (id, name, form, unit, pack_size, cold_chain, lead_time_days)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        m.id or generate_id(),
                        m.name,
                        m.form,
                        m.unit,
                        m.pack_size,
                        1 if m.cold_chain else 0,
                        m.lead_time_days,
                    )
                    for m in dataset.medicines
                ],
            )
            cur.executemany(
                f"""
                INSERT INTO {Tables.BATCHES}
                    (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        b.id or generate_id(),
                        b.facility_id,
                        b.medicine_id,
                        b.batch_no,
                        b.quantity,
                        b.reserved,
                        b.expiry_date.isoformat(),
                    )
                    for b in dataset.batches
                ],
            )
            cur.executemany(
                f"""
                INSERT INTO {Tables.CONSUMPTION}
                    (id, facility_id, medicine_id, date, quantity, stocked_out)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c.id or generate_id(),
                        c.facility_id,
                        c.medicine_id,
                        c.date.isoformat(),
                        c.quantity,
                        1 if c.stocked_out else 0,
                    )
                    for c in dataset.consumption
                ],
            )
            if dataset.incoming_orders:
                cur.executemany(
                    f"""
                    INSERT INTO {Tables.INCOMING_ORDERS}
                        (id, facility_id, medicine_id, quantity, expected_date, status)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            o.id or generate_id(),
                            o.facility_id,
                            o.medicine_id,
                            o.quantity,
                            o.expected_date.isoformat(),
                            o.status,
                        )
                        for o in dataset.incoming_orders
                    ],
                )

        for tr in extra_transfers:
            arr = tr.get("arrival_date")
            arr_val = arr.date().isoformat() if hasattr(arr, "date") else (
                arr.isoformat() if hasattr(arr, "isoformat") else arr
            )
            cur.execute(
                f"""
                INSERT INTO {Tables.TRANSFERS} (
                    id, from_id, to_id, medicine_id, batch_lines, quantity,
                    status, reason, history, run_id, distance_km, transit_days,
                    arrival_date, arrives_after_stockout, explanation
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tr.get("_id") or tr.get("id") or generate_id(),
                    tr["from_id"],
                    tr["to_id"],
                    tr["medicine_id"],
                    json.dumps(tr.get("batch_lines", [])),
                    tr["quantity"],
                    tr.get("status", "proposed"),
                    tr["reason"],
                    json.dumps(tr.get("history", [])),
                    tr.get("run_id"),
                    tr.get("distance_km"),
                    tr.get("transit_days"),
                    arr_val,
                    1 if tr.get("arrives_after_stockout", False) else 0,
                    tr.get("explanation"),
                ),
            )

        conn.commit()
    finally:
        conn.close()


def make_test_db_manager(db_path: Path) -> DatabaseManager:
    """Create a DatabaseManager configured for a local SQLite test file."""
    mgr = DatabaseManager()
    mgr.kind = "sqlite"
    mgr.db_name = str(db_path)
    mgr._sqlite_path = str(db_path)
    mgr._configured_url = f"sqlite:///{db_path}"
    return mgr


def make_get_db_override(mgr: DatabaseManager):
    """Build a FastAPI get_db dependency override backed by `mgr`."""

    async def _get_test_db():
        session = mgr.create_session()
        try:
            yield session
        finally:
            await session.close()

    return _get_test_db


def query_sqlite_all(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    """Run a quick read query against the SQLite test database for test assertions."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def setup_acceptance_test_db(tmp_path: Path):
    """Seed acceptance dataset + Pharm B/C into a temp SQLite DB and return manager + entities."""
    db_path = tmp_path / "acceptance.db"
    ds = build_acceptance_dataset()
    fac_a, fac_b, fac_c = ds.facilities
    med_x = ds.medicines[0]
    pw_hash = hash_password("DemoPass123!")
    extra_users = [
        UserDocument(
            _id="user-pharm-b",
            name="Pharmacist B",
            email="pharmb@mediflow.ai",
            password_hash=pw_hash,
            role=UserRole.PHARMACIST,
            facility_id=fac_b.id,
        ),
        UserDocument(
            _id="user-pharm-c",
            name="Pharmacist C",
            email="pharmc@mediflow.ai",
            password_hash=pw_hash,
            role=UserRole.PHARMACIST,
            facility_id=fac_c.id,
        ),
    ]
    seed_sqlite_sync(db_path, ds, extra_users=extra_users)
    mgr = make_test_db_manager(db_path)
    return mgr, db_path, ds, ds.reference_today, fac_a, fac_b, fac_c, med_x
