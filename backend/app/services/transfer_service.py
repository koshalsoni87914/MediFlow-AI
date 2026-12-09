from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId
from fastapi import HTTPException, status
from pymongo import ASCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import assert_facility_access, transfer_scope_filter
from app.core.indexes import Collections
from app.models import (
    BatchDocument,
    TransferDocument,
    TransferHistoryEntry,
    TransferStatus,
    UserDocument,
    UserRole,
)
from app.models.common import _convert_dates_for_mongo
from app.schemas.transfers import TransferAction, TransferItemResponse
from app.services.analysis_service import (
    get_reference_today,
    recalculate_procurement_for_pair,
    recalculate_risk_for_pair,
)

ACTION_TRANSITIONS: dict[TransferAction, tuple[TransferStatus, TransferStatus]] = {
    TransferAction.APPROVE: (TransferStatus.PROPOSED, TransferStatus.APPROVED),
    TransferAction.REJECT: (TransferStatus.PROPOSED, TransferStatus.REJECTED),
    TransferAction.CANCEL: (TransferStatus.APPROVED, TransferStatus.CANCELLED),
    TransferAction.DISPATCH: (TransferStatus.APPROVED, TransferStatus.DISPATCHED),
    TransferAction.RECEIVE: (TransferStatus.DISPATCHED, TransferStatus.RECEIVED),
}

STATUS_PRIORITY: dict[str, int] = {
    TransferStatus.PROPOSED.value: 0,
    TransferStatus.APPROVED.value: 1,
    TransferStatus.DISPATCHED.value: 2,
    TransferStatus.RECEIVED.value: 3,
    TransferStatus.REJECTED.value: 4,
    TransferStatus.CANCELLED.value: 5,
}


@asynccontextmanager
async def mongo_transaction(db: AsyncDatabase):
    """Open an ACID MongoDB session + transaction when a client is attached."""
    client = getattr(db, "client", None)
    if client is None or not hasattr(client, "start_session"):
        yield None
        return

    async with client.start_session() as session:
        async with await session.start_transaction():
            yield session


def _session_kw(session: Any) -> dict[str, Any]:
    return {"session": session} if session is not None else {}


async def _find_transfer_by_id(
    collection: Any,
    transfer_id: str,
    session: Any = None,
) -> dict[str, Any] | None:
    kw = _session_kw(session)
    doc = await collection.find_one({"_id": transfer_id}, **kw)
    if doc is None and ObjectId.is_valid(transfer_id):
        doc = await collection.find_one({"_id": ObjectId(transfer_id)}, **kw)
    return doc


async def _find_donor_batch(
    batches_col: Any,
    from_id: str,
    medicine_id: str,
    batch_id: str | None,
    batch_no: str,
    session: Any = None,
) -> dict[str, Any] | None:
    kw = _session_kw(session)
    if batch_id:
        doc = await batches_col.find_one({"_id": batch_id}, **kw)
        if doc is None and ObjectId.is_valid(batch_id):
            doc = await batches_col.find_one({"_id": ObjectId(batch_id)}, **kw)
        if doc is not None:
            return doc
    return await batches_col.find_one(
        {"facility_id": from_id, "medicine_id": medicine_id, "batch_no": batch_no},
        **kw,
    )


def compute_allowed_actions(user: UserDocument, transfer: TransferDocument) -> list[str]:
    """Return the transfer workflow actions permitted for `user` in the transfer's current state."""
    role = user.role
    st = transfer.status
    actions: list[str] = []

    if st == TransferStatus.PROPOSED.value:
        if role in (UserRole.DISTRICT_OFFICER.value, UserRole.ADMIN.value):
            actions.extend([TransferAction.APPROVE.value, TransferAction.REJECT.value])
    elif st == TransferStatus.APPROVED.value:
        if role in (UserRole.DISTRICT_OFFICER.value, UserRole.ADMIN.value):
            actions.append(TransferAction.CANCEL.value)
        if role == UserRole.ADMIN.value or (
            role == UserRole.PHARMACIST.value and user.facility_id == transfer.from_id
        ):
            actions.append(TransferAction.DISPATCH.value)
    elif st == TransferStatus.DISPATCHED.value:
        if role == UserRole.ADMIN.value or (
            role == UserRole.PHARMACIST.value and user.facility_id == transfer.to_id
        ):
            actions.append(TransferAction.RECEIVE.value)

    return actions


def _assert_action_permission(
    user: UserDocument,
    transfer: TransferDocument,
    action: TransferAction,
) -> None:
    role = user.role
    if action in (TransferAction.APPROVE, TransferAction.REJECT, TransferAction.CANCEL):
        if role not in (UserRole.DISTRICT_OFFICER.value, UserRole.ADMIN.value):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Only a district supply officer or admin can {action.value} a transfer",
            )
        return

    if action == TransferAction.DISPATCH:
        if role == UserRole.ADMIN.value:
            return
        if role == UserRole.PHARMACIST.value and user.facility_id == transfer.from_id:
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the donor facility pharmacist or admin can confirm dispatch",
        )

    if action == TransferAction.RECEIVE:
        if role == UserRole.ADMIN.value:
            return
        if role == UserRole.PHARMACIST.value and user.facility_id == transfer.to_id:
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the receiving facility pharmacist or admin can confirm receipt",
        )


async def list_transfers(
    db: AsyncDatabase,
    current_user: UserDocument,
    *,
    status_filter: TransferStatus | None = None,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[TransferItemResponse], int, int]:
    """List transfers scoped by role with enrichment and allowed actions."""
    query: dict[str, Any] = transfer_scope_filter(current_user)
    if facility_id and facility_id.strip():
        fid = facility_id.strip()
        assert_facility_access(current_user, fid)
        fac_clause = {"$or": [{"from_id": fid}, {"to_id": fid}]}
        if "$or" in query:
            query = {"$and": [query, fac_clause]}
        else:
            query = fac_clause

    if status_filter is not None:
        query["status"] = status_filter.value
    if medicine_id and medicine_id.strip():
        query["medicine_id"] = medicine_id.strip()

    facilities = await db[Collections.FACILITIES].find({}, {"_id": 1, "name": 1}).to_list(length=None)
    medicines = await db[Collections.MEDICINES].find(
        {}, {"_id": 1, "name": 1, "unit": 1, "cold_chain": 1}
    ).to_list(length=None)
    fac_names = {str(f["_id"]): str(f["name"]) for f in facilities}
    med_info = {str(m["_id"]): m for m in medicines}

    docs = await db[Collections.TRANSFERS].find(query).to_list(length=None)

    if search and search.strip():
        term = search.strip().lower()
        docs = [
            d
            for d in docs
            if term in fac_names.get(str(d.get("from_id")), "").lower()
            or term in fac_names.get(str(d.get("to_id")), "").lower()
            or term in str(med_info.get(str(d.get("medicine_id")), {}).get("name", "")).lower()
            or term in str(d.get("reason", "")).lower()
        ]

    docs.sort(
        key=lambda d: (
            STATUS_PRIORITY.get(str(d.get("status")), 99),
            -int(d.get("quantity", 0)),
        )
    )

    total = len(docs)
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    start = (page - 1) * page_size
    sliced = docs[start : start + page_size]

    items: list[TransferItemResponse] = []
    for doc in sliced:
        tr = TransferDocument.model_validate(doc)
        med = med_info.get(tr.medicine_id, {})
        items.append(
            TransferItemResponse(
                **tr.model_dump(by_alias=True),
                from_name=fac_names.get(tr.from_id),
                to_name=fac_names.get(tr.to_id),
                medicine_name=med.get("name"),
                medicine_unit=med.get("unit"),
                cold_chain=bool(med.get("cold_chain", False)),
                allowed_actions=compute_allowed_actions(current_user, tr),
            )
        )

    return items, total, pages


async def _enrich_transfer(
    db: AsyncDatabase,
    current_user: UserDocument,
    transfer_doc: dict[str, Any],
) -> TransferItemResponse:
    tr = TransferDocument.model_validate(transfer_doc)
    from_fac = await db[Collections.FACILITIES].find_one({"_id": tr.from_id}, {"name": 1})
    to_fac = await db[Collections.FACILITIES].find_one({"_id": tr.to_id}, {"name": 1})
    med = await db[Collections.MEDICINES].find_one(
        {"_id": tr.medicine_id}, {"name": 1, "unit": 1, "cold_chain": 1}
    )
    return TransferItemResponse(
        **tr.model_dump(by_alias=True),
        from_name=from_fac["name"] if from_fac else None,
        to_name=to_fac["name"] if to_fac else None,
        medicine_name=med["name"] if med else None,
        medicine_unit=med["unit"] if med else None,
        cold_chain=bool(med.get("cold_chain", False)) if med else False,
        allowed_actions=compute_allowed_actions(current_user, tr),
    )


async def execute_transfer_action(
    db: AsyncDatabase,
    current_user: UserDocument,
    transfer_id: str,
    action: TransferAction,
    note: str | None = None,
) -> TransferItemResponse:
    """Execute a transactional, role-enforced transfer workflow state transition."""
    expected_status, target_status = ACTION_TRANSITIONS[action]
    reference_today = await get_reference_today(db)
    now = datetime.now(timezone.utc)

    # Pre-check existence and role permission before opening write transaction
    initial_doc = await _find_transfer_by_id(db[Collections.TRANSFERS], transfer_id)
    if initial_doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transfer not found")

    initial_transfer = TransferDocument.model_validate(initial_doc)
    _assert_action_permission(current_user, initial_transfer, action)

    history_entry = TransferHistoryEntry(
        status=target_status,
        changed_by=current_user.id,
        note=note.strip() if note and note.strip() else f"Action: {action.value}",
        timestamp=now,
    ).model_dump()

    updated_transfer_doc: dict[str, Any] | None = None

    async with mongo_transaction(db) as session:
        kw = _session_kw(session)
        transfers_col = db[Collections.TRANSFERS]
        batches_col = db[Collections.BATCHES]

        current_doc = await _find_transfer_by_id(transfers_col, transfer_id, session=session)
        if current_doc is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transfer not found")

        current_transfer = TransferDocument.model_validate(current_doc)
        _assert_action_permission(current_user, current_transfer, action)

        # Atomically claim the transition only if current status matches expected_status
        updated_transfer_doc = await transfers_col.find_one_and_update(
            {"_id": current_doc["_id"], "status": expected_status.value},
            {
                "$set": {"status": target_status.value},
                "$push": {"history": history_entry},
            },
            return_document=ReturnDocument.AFTER,
            **kw,
        )
        if updated_transfer_doc is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot {action.value} transfer in '{current_transfer.status}' state",
            )

        if action == TransferAction.APPROVE:
            today_dt = datetime(
                reference_today.year, reference_today.month, reference_today.day, tzinfo=timezone.utc
            )
            for line in current_transfer.batch_lines:
                batch_doc = await _find_donor_batch(
                    batches_col,
                    current_transfer.from_id,
                    current_transfer.medicine_id,
                    line.batch_id,
                    line.batch_no,
                    session=session,
                )
                if batch_doc is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Donor batch '{line.batch_no}' no longer exists",
                    )

                reserved_batch = await batches_col.find_one_and_update(
                    {
                        "_id": batch_doc["_id"],
                        "expiry_date": {"$gt": today_dt},
                        "$expr": {
                            "$gte": [
                                {"$subtract": ["$quantity", "$reserved"]},
                                line.quantity,
                            ]
                        },
                    },
                    {"$inc": {"reserved": line.quantity}},
                    return_document=ReturnDocument.AFTER,
                    **kw,
                )
                if reserved_batch is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            f"Insufficient unreserved non-expired stock on donor batch "
                            f"'{line.batch_no}' to reserve {line.quantity} units"
                        ),
                    )

        elif action == TransferAction.CANCEL:
            for line in current_transfer.batch_lines:
                batch_doc = await _find_donor_batch(
                    batches_col,
                    current_transfer.from_id,
                    current_transfer.medicine_id,
                    line.batch_id,
                    line.batch_no,
                    session=session,
                )
                if batch_doc is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Donor batch '{line.batch_no}' not found to release reservation",
                    )

                released = await batches_col.find_one_and_update(
                    {"_id": batch_doc["_id"], "reserved": {"$gte": line.quantity}},
                    {"$inc": {"reserved": -line.quantity}},
                    return_document=ReturnDocument.AFTER,
                    **kw,
                )
                if released is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Cannot release {line.quantity} reserved units on batch '{line.batch_no}'",
                    )

        elif action == TransferAction.DISPATCH:
            for line in current_transfer.batch_lines:
                batch_doc = await _find_donor_batch(
                    batches_col,
                    current_transfer.from_id,
                    current_transfer.medicine_id,
                    line.batch_id,
                    line.batch_no,
                    session=session,
                )
                if batch_doc is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Donor batch '{line.batch_no}' not found for dispatch",
                    )

                deducted = await batches_col.find_one_and_update(
                    {
                        "_id": batch_doc["_id"],
                        "quantity": {"$gte": line.quantity},
                        "reserved": {"$gte": line.quantity},
                    },
                    {"$inc": {"quantity": -line.quantity, "reserved": -line.quantity}},
                    return_document=ReturnDocument.AFTER,
                    **kw,
                )
                if deducted is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Insufficient quantity/reserved stock on batch '{line.batch_no}' to dispatch",
                    )

        elif action == TransferAction.RECEIVE:
            for line in current_transfer.batch_lines:
                existing_recv = await batches_col.find_one(
                    {
                        "facility_id": current_transfer.to_id,
                        "medicine_id": current_transfer.medicine_id,
                        "batch_no": line.batch_no,
                    },
                    **kw,
                )
                if existing_recv is not None:
                    await batches_col.update_one(
                        {"_id": existing_recv["_id"]},
                        {"$inc": {"quantity": line.quantity}},
                        **kw,
                    )
                else:
                    expiry = line.expiry_date
                    if expiry is None:
                        donor_batch = await _find_donor_batch(
                            batches_col,
                            current_transfer.from_id,
                            current_transfer.medicine_id,
                            line.batch_id,
                            line.batch_no,
                            session=session,
                        )
                        if donor_batch is not None:
                            exp_raw = donor_batch["expiry_date"]
                            expiry = exp_raw.date() if isinstance(exp_raw, datetime) else exp_raw
                        else:
                            expiry = reference_today + timedelta(days=180)

                    new_batch = BatchDocument(
                        facility_id=current_transfer.to_id,
                        medicine_id=current_transfer.medicine_id,
                        batch_no=line.batch_no,
                        quantity=line.quantity,
                        reserved=0,
                        expiry_date=expiry,
                    )
                    await batches_col.insert_one(
                        _convert_dates_for_mongo(new_batch.to_mongo()),
                        **kw,
                    )

    assert updated_transfer_doc is not None

    if action in (TransferAction.APPROVE, TransferAction.CANCEL, TransferAction.RECEIVE):
        await recalculate_risk_for_pair(db, initial_transfer.to_id, initial_transfer.medicine_id)
        await recalculate_risk_for_pair(db, initial_transfer.from_id, initial_transfer.medicine_id)
        await recalculate_procurement_for_pair(db, initial_transfer.to_id, initial_transfer.medicine_id)
        await recalculate_procurement_for_pair(db, initial_transfer.from_id, initial_transfer.medicine_id)

    return await _enrich_transfer(db, current_user, updated_transfer_doc)
