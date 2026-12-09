import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pymongo import ASCENDING
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.api.deps import (
    assert_facility_access,
    facility_scope_filter,
    require_any_authenticated,
    require_roles,
)
from app.core.database import get_db
from app.core.indexes import Collections
from app.models import BatchDocument, UserDocument, UserRole
from app.schemas import (
    BatchCreate,
    BatchResponse,
    CsvUploadResponse,
    InventoryItemResponse,
    PaginatedResponse,
    StockUpdateRequest,
)
from app.services.analysis_service import get_reference_today
from app.services.common import find_doc_by_id, paginate_query
from app.services.inventory_service import (
    process_consumption_csv,
    process_inventory_csv,
    update_batch_stock_atomically,
)

MAX_CSV_BYTES = 10 * 1024 * 1024  # 10 MB limit for CSV uploads

router = APIRouter(tags=["inventory"])

require_stock_editor = require_roles(UserRole.PHARMACIST, UserRole.ADMIN)


@router.get("/inventory", response_model=PaginatedResponse[InventoryItemResponse])
async def list_inventory(
    facility_id: str | None = Query(default=None),
    medicine_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    expiring_within_days: int | None = Query(default=None, ge=0),
    in_stock_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    current_user: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> PaginatedResponse[InventoryItemResponse]:
    """List batch-level inventory scoped by role with filtering and pagination."""
    query: dict[str, Any] = facility_scope_filter(current_user, facility_id)

    if medicine_id and medicine_id.strip():
        query["medicine_id"] = medicine_id.strip()

    if in_stock_only:
        query["quantity"] = {"$gt": 0}

    if expiring_within_days is not None:
        ref_today = await get_reference_today(db)
        cutoff = ref_today + timedelta(days=expiring_within_days)
        query["expiry_date"] = {
            "$lte": datetime(cutoff.year, cutoff.month, cutoff.day, 23, 59, 59, tzinfo=timezone.utc)
        }

    facilities = await db[Collections.FACILITIES].find({}, {"_id": 1, "name": 1}).to_list(length=None)
    medicines = await db[Collections.MEDICINES].find(
        {}, {"_id": 1, "name": 1, "unit": 1, "cold_chain": 1}
    ).to_list(length=None)

    fac_names = {str(f["_id"]): str(f["name"]) for f in facilities}
    med_info = {str(m["_id"]): m for m in medicines}

    if search and search.strip():
        term = search.strip()
        lowered = term.lower()
        matching_fac_ids = [fid for fid, name in fac_names.items() if lowered in name.lower()]
        matching_med_ids = [
            mid for mid, med in med_info.items() if lowered in str(med.get("name", "")).lower()
        ]
        or_clauses: list[dict[str, Any]] = [
            {"batch_no": {"$regex": re.escape(term), "$options": "i"}},
        ]
        if matching_fac_ids:
            or_clauses.append({"facility_id": {"$in": matching_fac_ids}})
        if matching_med_ids:
            or_clauses.append({"medicine_id": {"$in": matching_med_ids}})
        query["$or"] = or_clauses

    docs, total, pages = await paginate_query(
        db[Collections.BATCHES],
        query,
        sort=[("expiry_date", ASCENDING), ("batch_no", ASCENDING)],
        page=page,
        page_size=page_size,
    )

    risks = await db[Collections.RISKS].find(
        {},
        {
            "facility_id": 1,
            "medicine_id": 1,
            "days_of_cover": 1,
            "level": 1,
            "stockout_date": 1,
            "expiry_units": 1,
        },
    ).to_list(length=None)
    risk_map = {
        (str(r["facility_id"]), str(r["medicine_id"])): r
        for r in risks
    }

    items: list[InventoryItemResponse] = []
    for doc in docs:
        batch = BatchDocument.model_validate(doc)
        med = med_info.get(batch.medicine_id, {})
        risk_doc = risk_map.get((batch.facility_id, batch.medicine_id), {})
        stockout_raw = risk_doc.get("stockout_date")
        stockout_val = stockout_raw.date() if isinstance(stockout_raw, datetime) else stockout_raw
        items.append(
            InventoryItemResponse(
                _id=batch.id or "",
                facility_id=batch.facility_id,
                medicine_id=batch.medicine_id,
                batch_no=batch.batch_no,
                quantity=batch.quantity,
                reserved=batch.reserved,
                expiry_date=batch.expiry_date,
                available=max(0, batch.quantity - batch.reserved),
                facility_name=fac_names.get(batch.facility_id),
                medicine_name=med.get("name"),
                medicine_unit=med.get("unit"),
                cold_chain=bool(med.get("cold_chain", False)),
                days_of_cover=risk_doc.get("days_of_cover"),
                risk_level=risk_doc.get("level"),
                stockout_date=stockout_val,
                expiry_risk_units=risk_doc.get("expiry_units"),
            )
        )

    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


@router.post("/inventory", response_model=BatchResponse, status_code=status.HTTP_201_CREATED)
async def create_batch(
    payload: BatchCreate,
    current_user: UserDocument = Depends(require_stock_editor),
    db: AsyncDatabase = Depends(get_db),
) -> BatchResponse:
    """Create a new stock batch (pharmacists scoped to their own facility)."""
    assert_facility_access(current_user, payload.facility_id)

    if await find_doc_by_id(db[Collections.FACILITIES], payload.facility_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Facility not found")
    if await find_doc_by_id(db[Collections.MEDICINES], payload.medicine_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found")

    batch = BatchDocument(**payload.model_dump())
    try:
        res = await db[Collections.BATCHES].insert_one(batch.to_mongo())
    except DuplicateKeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Batch already exists for this facility and medicine",
        ) from exc

    created = await db[Collections.BATCHES].find_one({"_id": res.inserted_id})
    return BatchResponse.model_validate(created)


@router.patch("/inventory/{batch_id}", response_model=BatchResponse)
async def update_batch_stock(
    batch_id: str,
    payload: StockUpdateRequest,
    current_user: UserDocument = Depends(require_stock_editor),
    db: AsyncDatabase = Depends(get_db),
) -> BatchResponse:
    """Atomically update stock quantity or expiry date on a batch."""
    updated = await update_batch_stock_atomically(db, current_user, batch_id, payload)
    return BatchResponse.model_validate(updated.model_dump(by_alias=True))


@router.post("/inventory/upload", response_model=CsvUploadResponse)
async def upload_inventory_csv(
    file: UploadFile = File(...),
    current_user: UserDocument = Depends(require_stock_editor),
    db: AsyncDatabase = Depends(get_db),
) -> CsvUploadResponse:
    """Upload batch inventory CSV with row-level validation and idempotent upsert."""
    content = await file.read()
    if len(content) > MAX_CSV_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="CSV file exceeds maximum allowed size of 10 MB",
        )
    return await process_inventory_csv(db, current_user, content)


@router.post("/consumption/upload", response_model=CsvUploadResponse)
async def upload_consumption_csv(
    file: UploadFile = File(...),
    current_user: UserDocument = Depends(require_stock_editor),
    db: AsyncDatabase = Depends(get_db),
) -> CsvUploadResponse:
    """Upload daily consumption CSV with row-level validation and idempotent upsert."""
    content = await file.read()
    if len(content) > MAX_CSV_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="CSV file exceeds maximum allowed size of 10 MB",
        )
    return await process_consumption_csv(db, current_user, content)
