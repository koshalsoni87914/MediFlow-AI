from pymongo import ASCENDING, IndexModel
from pymongo.asynchronous.database import AsyncDatabase


class Collections:
    """Canonical MongoDB collection names from the PRD."""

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


COLLECTION_INDEXES: dict[str, list[IndexModel]] = {
    Collections.USERS: [
        IndexModel([("email", ASCENDING)], unique=True, name="uq_users_email"),
        IndexModel([("role", ASCENDING), ("facility_id", ASCENDING)], name="idx_users_role_facility"),
    ],
    Collections.FACILITIES: [
        IndexModel([("name", ASCENDING)], unique=True, name="uq_facilities_name"),
    ],
    Collections.MEDICINES: [
        IndexModel([("name", ASCENDING)], unique=True, name="uq_medicines_name"),
    ],
    Collections.BATCHES: [
        IndexModel(
            [("facility_id", ASCENDING), ("medicine_id", ASCENDING), ("batch_no", ASCENDING)],
            unique=True,
            name="uq_batches_facility_medicine_batch_no",
        ),
        IndexModel(
            [("facility_id", ASCENDING), ("medicine_id", ASCENDING), ("expiry_date", ASCENDING)],
            name="idx_batches_fefo",
        ),
    ],
    Collections.CONSUMPTION: [
        IndexModel(
            [("facility_id", ASCENDING), ("medicine_id", ASCENDING), ("date", ASCENDING)],
            unique=True,
            name="uq_consumption_fac_med_date",
        ),
    ],
    Collections.INCOMING_ORDERS: [
        IndexModel(
            [("facility_id", ASCENDING), ("medicine_id", ASCENDING), ("expected_date", ASCENDING)],
            name="idx_incoming_orders_fac_med_date",
        ),
        IndexModel([("status", ASCENDING)], name="idx_incoming_orders_status"),
    ],
    Collections.FORECASTS: [
        IndexModel(
            [("facility_id", ASCENDING), ("medicine_id", ASCENDING), ("run_id", ASCENDING)],
            unique=True,
            name="uq_forecasts_fac_med_run",
        ),
    ],
    Collections.RISKS: [
        IndexModel(
            [("facility_id", ASCENDING), ("medicine_id", ASCENDING)],
            unique=True,
            name="uq_risks_fac_med",
        ),
        IndexModel(
            [("level", ASCENDING), ("stockout_date", ASCENDING)],
            name="idx_risks_level_stockout",
        ),
    ],
    Collections.TRANSFERS: [
        IndexModel(
            [("status", ASCENDING), ("medicine_id", ASCENDING)],
            name="idx_transfers_status_medicine",
        ),
        IndexModel(
            [("from_id", ASCENDING), ("status", ASCENDING)],
            name="idx_transfers_from_status",
        ),
        IndexModel(
            [("to_id", ASCENDING), ("status", ASCENDING)],
            name="idx_transfers_to_status",
        ),
    ],
    Collections.PROCUREMENT: [
        IndexModel(
            [("run_id", ASCENDING), ("facility_id", ASCENDING), ("medicine_id", ASCENDING)],
            unique=True,
            name="uq_procurement_run_fac_med",
        ),
        IndexModel([("order_by", ASCENDING)], name="idx_procurement_order_by"),
    ],
}


async def ensure_indexes(db: AsyncDatabase) -> None:
    """Create all MongoDB indexes idempotently."""
    for collection_name, index_models in COLLECTION_INDEXES.items():
        if index_models:
            await db[collection_name].create_indexes(index_models)
