import json
from datetime import date, datetime
from typing import Any
from uuid import uuid4


def generate_id() -> str:
    """Return a compact hex UUID primary key string."""
    return uuid4().hex


class Tables:
    """Canonical PostgreSQL/Supabase table names for MediFlow AI."""

    USERS = "users"
    FACILITIES = "facilities"
    MEDICINES = "medicines"
    BATCHES = "batches"
    CONSUMPTION = "consumption"
    INCOMING_ORDERS = "incoming_orders"
    FORECASTS = "forecasts"
    RISKS = "risks"
    TRANSFERS = "transfers"
    PROCUREMENT = "procurement"
    SETTINGS = "settings"


# Backwards-compatible alias for code referencing collection/table names
Collections = Tables

JSON_COLUMNS = frozenset({"daily_values", "batch_lines", "history"})
BOOL_COLUMNS = frozenset(
    {"has_cold_storage", "cold_chain", "stocked_out", "arrives_after_stockout"}
)

SCHEMA_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL,
        facility_id TEXT NULL,
        CONSTRAINT uq_users_email UNIQUE (email)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_users_role_facility ON users (role, facility_id)",
    """
    CREATE TABLE IF NOT EXISTS facilities (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        type TEXT NOT NULL,
        latitude DOUBLE PRECISION NOT NULL CHECK (latitude >= -90.0 AND latitude <= 90.0),
        longitude DOUBLE PRECISION NOT NULL CHECK (longitude >= -180.0 AND longitude <= 180.0),
        has_cold_storage BOOLEAN NOT NULL DEFAULT FALSE,
        CONSTRAINT uq_facilities_name UNIQUE (name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS medicines (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        form TEXT NOT NULL,
        unit TEXT NOT NULL,
        pack_size INTEGER NOT NULL CHECK (pack_size >= 1),
        cold_chain BOOLEAN NOT NULL DEFAULT FALSE,
        lead_time_days INTEGER NOT NULL CHECK (lead_time_days >= 0),
        CONSTRAINT uq_medicines_name UNIQUE (name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS batches (
        id TEXT PRIMARY KEY,
        facility_id TEXT NOT NULL,
        medicine_id TEXT NOT NULL,
        batch_no TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity >= 0),
        reserved INTEGER NOT NULL DEFAULT 0 CHECK (reserved >= 0),
        expiry_date DATE NOT NULL,
        CONSTRAINT ck_batches_reserved_lte_qty CHECK (reserved <= quantity),
        CONSTRAINT uq_batches_facility_medicine_batch_no UNIQUE (facility_id, medicine_id, batch_no)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_batches_fefo ON batches (facility_id, medicine_id, expiry_date)",
    """
    CREATE TABLE IF NOT EXISTS consumption (
        id TEXT PRIMARY KEY,
        facility_id TEXT NOT NULL,
        medicine_id TEXT NOT NULL,
        date DATE NOT NULL,
        quantity DOUBLE PRECISION NOT NULL CHECK (quantity >= 0),
        stocked_out BOOLEAN NOT NULL DEFAULT FALSE,
        CONSTRAINT uq_consumption_fac_med_date UNIQUE (facility_id, medicine_id, date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS incoming_orders (
        id TEXT PRIMARY KEY,
        facility_id TEXT NOT NULL,
        medicine_id TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity >= 0),
        expected_date DATE NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_incoming_orders_fac_med_date ON incoming_orders (facility_id, medicine_id, expected_date)",
    "CREATE INDEX IF NOT EXISTS idx_incoming_orders_status ON incoming_orders (status)",
    """
    CREATE TABLE IF NOT EXISTS forecasts (
        id TEXT PRIMARY KEY,
        facility_id TEXT NOT NULL,
        medicine_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        daily_values JSON NOT NULL,
        model TEXT NOT NULL,
        error DOUBLE PRECISION NOT NULL CHECK (error >= 0),
        baseline_error DOUBLE PRECISION NULL,
        xgboost_error DOUBLE PRECISION NULL,
        CONSTRAINT uq_forecasts_fac_med_run UNIQUE (facility_id, medicine_id, run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS risks (
        id TEXT PRIMARY KEY,
        facility_id TEXT NOT NULL,
        medicine_id TEXT NOT NULL,
        level TEXT NOT NULL,
        stockout_date DATE NULL,
        expiry_units INTEGER NOT NULL DEFAULT 0 CHECK (expiry_units >= 0),
        run_id TEXT NULL,
        days_of_cover DOUBLE PRECISION NULL,
        analyzed_at TIMESTAMP NULL,
        explanation TEXT NULL,
        CONSTRAINT uq_risks_fac_med UNIQUE (facility_id, medicine_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_risks_level_stockout ON risks (level, stockout_date)",
    """
    CREATE TABLE IF NOT EXISTS transfers (
        id TEXT PRIMARY KEY,
        from_id TEXT NOT NULL,
        to_id TEXT NOT NULL,
        medicine_id TEXT NOT NULL,
        batch_lines JSON NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity >= 0),
        status TEXT NOT NULL DEFAULT 'proposed',
        reason TEXT NOT NULL,
        history JSON NOT NULL,
        run_id TEXT NULL,
        distance_km DOUBLE PRECISION NULL,
        transit_days INTEGER NULL,
        arrival_date DATE NULL,
        arrives_after_stockout BOOLEAN NOT NULL DEFAULT FALSE,
        explanation TEXT NULL,
        CONSTRAINT ck_transfers_distinct_facilities CHECK (from_id <> to_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_transfers_status_medicine ON transfers (status, medicine_id)",
    "CREATE INDEX IF NOT EXISTS idx_transfers_from_status ON transfers (from_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_transfers_to_status ON transfers (to_id, status)",
    """
    CREATE TABLE IF NOT EXISTS procurement (
        id TEXT PRIMARY KEY,
        facility_id TEXT NOT NULL,
        medicine_id TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity >= 0),
        order_by DATE NOT NULL,
        run_id TEXT NOT NULL,
        usable_stock INTEGER NOT NULL DEFAULT 0,
        incoming_orders_qty INTEGER NOT NULL DEFAULT 0,
        approved_inbound_qty INTEGER NOT NULL DEFAULT 0,
        explanation TEXT NULL,
        CONSTRAINT uq_procurement_run_fac_med UNIQUE (run_id, facility_id, medicine_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_procurement_order_by ON procurement (order_by)",
    """
    CREATE TABLE IF NOT EXISTS settings (
        id TEXT PRIMARY KEY,
        safety_days INTEGER NOT NULL DEFAULT 7 CHECK (safety_days >= 0),
        max_distance_km DOUBLE PRECISION NOT NULL DEFAULT 100.0 CHECK (max_distance_km > 0),
        min_shelf_life_days INTEGER NOT NULL DEFAULT 14 CHECK (min_shelf_life_days >= 0),
        review_days INTEGER NOT NULL DEFAULT 14 CHECK (review_days >= 0),
        donor_surplus_horizon_days INTEGER NOT NULL DEFAULT 30 CHECK (donor_surplus_horizon_days >= 1),
        critical_days INTEGER NOT NULL DEFAULT 7,
        watch_buffer_days INTEGER NOT NULL DEFAULT 14
    )
    """,
]

EXPECTED_INDEXES: dict[str, set[str]] = {
    Tables.USERS: {"uq_users_email", "idx_users_role_facility"},
    Tables.FACILITIES: {"uq_facilities_name"},
    Tables.MEDICINES: {"uq_medicines_name"},
    Tables.BATCHES: {"uq_batches_facility_medicine_batch_no", "idx_batches_fefo"},
    Tables.CONSUMPTION: {"uq_consumption_fac_med_date"},
    Tables.INCOMING_ORDERS: {"idx_incoming_orders_fac_med_date", "idx_incoming_orders_status"},
    Tables.FORECASTS: {"uq_forecasts_fac_med_run"},
    Tables.RISKS: {"uq_risks_fac_med", "idx_risks_level_stockout"},
    Tables.TRANSFERS: {
        "idx_transfers_status_medicine",
        "idx_transfers_from_status",
        "idx_transfers_to_status",
    },
    Tables.PROCUREMENT: {"uq_procurement_run_fac_med", "idx_procurement_order_by"},
}


def serialize_param(value: Any, *, is_postgres: bool) -> Any:
    """Convert Python date/datetime/list/dict/bool into DB-driver-safe values."""
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    if not is_postgres:
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, bool):
            return 1 if value else 0
    return value


def normalize_row(row_dict: dict[str, Any]) -> dict[str, Any]:
    """Decode JSON/boolean fields and attach `_id` alias for Pydantic response models."""
    out = dict(row_dict)
    if "id" in out and "_id" not in out:
        out["_id"] = out["id"]
    for col in JSON_COLUMNS:
        if col in out and isinstance(out[col], str):
            out[col] = json.loads(out[col])
    for col in BOOL_COLUMNS:
        if col in out and isinstance(out[col], int):
            out[col] = bool(out[col])
    return out
