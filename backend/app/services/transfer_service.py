from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status

from app.api.deps import assert_facility_access, transfer_scope_filter
from app.core.database import DatabaseSession
from app.core.indexes import Tables, generate_id
from app.models import (
    BatchDocument,
    TransferDocument,
    TransferHistoryEntry,
    TransferStatus,
    UserDocument,
    UserRole,
)
from app.schemas.transfers import TransferAction, TransferItemResponse
from app.services.analysis_service import (
    get_reference_today,
    recalculate_procurement_for_pair,
    recalculate_risk_for_pair,
)
from app.services.common import find_row_by_id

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


async def _find_donor_batch(
    db: DatabaseSession,
    from_id: str,
    medicine_id: str,
    batch_id: str | None,
    batch_no: str,
) -> dict[str, Any] | None:
    if batch_id:
        row = await db.fetch_one(f"SELECT * FROM {Tables.BATCHES} WHERE id = %s", (batch_id,))
        if row is not None:
            return row
    return await db.fetch_one(
        f"""
        SELECT * FROM {Tables.BATCHES}
        WHERE facility_id = %s AND medicine_id = %s AND batch_no = %s
        """,
        (from_id, medicine_id, batch_no),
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
    db: DatabaseSession,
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
    scope = transfer_scope_filter(current_user)
    clauses: list[str] = []
    params: list[Any] = []

    if "$or" in scope and current_user.facility_id:
        clauses.append("(from_id = %s OR to_id = %s)")
        params.extend([current_user.facility_id, current_user.facility_id])

    if facility_id and facility_id.strip():
        fid = facility_id.strip()
        assert_facility_access(current_user, fid)
        clauses.append("(from_id = %s OR to_id = %s)")
        params.extend([fid, fid])

    if status_filter is not None:
        clauses.append("status = %s")
        params.append(status_filter.value)
    if medicine_id and medicine_id.strip():
        clauses.append("medicine_id = %s")
        params.append(medicine_id.strip())

    facilities = await db.fetch_all(f"SELECT id, name FROM {Tables.FACILITIES}")
    medicines = await db.fetch_all(f"SELECT id, name, unit, cold_chain FROM {Tables.MEDICINES}")
    fac_names = {str(f["id"]): str(f["name"]) for f in facilities}
    med_info = {str(m["id"]): m for m in medicines}

    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = await db.fetch_all(f"SELECT * FROM {Tables.TRANSFERS}{where_sql}", params)

    if search and search.strip():
        term = search.strip().lower()
        rows = [
            d
            for d in rows
            if term in fac_names.get(str(d.get("from_id")), "").lower()
            or term in fac_names.get(str(d.get("to_id")), "").lower()
            or term in str(med_info.get(str(d.get("medicine_id")), {}).get("name", "")).lower()
            or term in str(d.get("reason", "")).lower()
        ]

    rows.sort(
        key=lambda d: (
            STATUS_PRIORITY.get(str(d.get("status")), 99),
            -int(d.get("quantity", 0)),
        )
    )

    total = len(rows)
    pages = (total + page_size - 1) // page_size if total > 0 else 0
    start = (page - 1) * page_size
    sliced = rows[start : start + page_size]

    items: list[TransferItemResponse] = []
    for row in sliced:
        tr = TransferDocument.model_validate(row)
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
    db: DatabaseSession,
    current_user: UserDocument,
    transfer_row: dict[str, Any],
) -> TransferItemResponse:
    tr = TransferDocument.model_validate(transfer_row)
    from_fac = await db.fetch_one(f"SELECT name FROM {Tables.FACILITIES} WHERE id = %s", (tr.from_id,))
    to_fac = await db.fetch_one(f"SELECT name FROM {Tables.FACILITIES} WHERE id = %s", (tr.to_id,))
    med = await db.fetch_one(
        f"SELECT name, unit, cold_chain FROM {Tables.MEDICINES} WHERE id = %s",
        (tr.medicine_id,),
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
    db: DatabaseSession,
    current_user: UserDocument,
    transfer_id: str,
    action: TransferAction,
    note: str | None = None,
) -> TransferItemResponse:
    """Execute a transactional, role-enforced transfer workflow state transition."""
    expected_status, target_status = ACTION_TRANSITIONS[action]
    reference_today = await get_reference_today(db)
    now = datetime.now(timezone.utc)

    initial_row = await find_row_by_id(db, Tables.TRANSFERS, transfer_id)
    if initial_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transfer not found")

    initial_transfer = TransferDocument.model_validate(initial_row)
    _assert_action_permission(current_user, initial_transfer, action)

    history_entry = TransferHistoryEntry(
        status=target_status,
        changed_by=current_user.id,
        note=note.strip() if note and note.strip() else f"Action: {action.value}",
        timestamp=now,
    ).model_dump(mode="json")

    updated_transfer_row: dict[str, Any] | None = None

    async with db.transaction():
        current_row = await find_row_by_id(db, Tables.TRANSFERS, transfer_id)
        if current_row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transfer not found")

        current_transfer = TransferDocument.model_validate(current_row)
        _assert_action_permission(current_user, current_transfer, action)

        new_history = list(current_row.get("history") or []) + [history_entry]

        updated_transfer_row = await db.fetch_one(
            f"""
            UPDATE {Tables.TRANSFERS}
            SET status = %s, history = %s
            WHERE id = %s AND status = %s
            RETURNING *
            """,
            (target_status.value, new_history, current_row["id"], expected_status.value),
        )
        if updated_transfer_row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot {action.value} transfer in '{current_transfer.status}' state",
            )

        if action == TransferAction.APPROVE:
            for line in current_transfer.batch_lines:
                batch_row = await _find_donor_batch(
                    db,
                    current_transfer.from_id,
                    current_transfer.medicine_id,
                    line.batch_id,
                    line.batch_no,
                )
                if batch_row is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Donor batch '{line.batch_no}' no longer exists",
                    )

                reserved_batch = await db.fetch_one(
                    f"""
                    UPDATE {Tables.BATCHES}
                    SET reserved = reserved + %s
                    WHERE id = %s AND expiry_date > %s AND (quantity - reserved) >= %s
                    RETURNING *
                    """,
                    (line.quantity, batch_row["id"], reference_today, line.quantity),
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
                batch_row = await _find_donor_batch(
                    db,
                    current_transfer.from_id,
                    current_transfer.medicine_id,
                    line.batch_id,
                    line.batch_no,
                )
                if batch_row is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Donor batch '{line.batch_no}' not found to release reservation",
                    )

                released = await db.fetch_one(
                    f"""
                    UPDATE {Tables.BATCHES}
                    SET reserved = reserved - %s
                    WHERE id = %s AND reserved >= %s
                    RETURNING *
                    """,
                    (line.quantity, batch_row["id"], line.quantity),
                )
                if released is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Cannot release {line.quantity} reserved units on batch '{line.batch_no}'",
                    )

        elif action == TransferAction.DISPATCH:
            for line in current_transfer.batch_lines:
                batch_row = await _find_donor_batch(
                    db,
                    current_transfer.from_id,
                    current_transfer.medicine_id,
                    line.batch_id,
                    line.batch_no,
                )
                if batch_row is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Donor batch '{line.batch_no}' not found for dispatch",
                    )

                deducted = await db.fetch_one(
                    f"""
                    UPDATE {Tables.BATCHES}
                    SET quantity = quantity - %s, reserved = reserved - %s
                    WHERE id = %s AND quantity >= %s AND reserved >= %s
                    RETURNING *
                    """,
                    (
                        line.quantity,
                        line.quantity,
                        batch_row["id"],
                        line.quantity,
                        line.quantity,
                    ),
                )
                if deducted is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Insufficient quantity/reserved stock on batch '{line.batch_no}' to dispatch",
                    )

        elif action == TransferAction.RECEIVE:
            for line in current_transfer.batch_lines:
                existing_recv = await db.fetch_one(
                    f"""
                    SELECT * FROM {Tables.BATCHES}
                    WHERE facility_id = %s AND medicine_id = %s AND batch_no = %s
                    """,
                    (current_transfer.to_id, current_transfer.medicine_id, line.batch_no),
                )
                if existing_recv is not None:
                    await db.execute(
                        f"UPDATE {Tables.BATCHES} SET quantity = quantity + %s WHERE id = %s",
                        (line.quantity, existing_recv["id"]),
                    )
                else:
                    expiry = line.expiry_date
                    if expiry is None:
                        donor_batch = await _find_donor_batch(
                            db,
                            current_transfer.from_id,
                            current_transfer.medicine_id,
                            line.batch_id,
                            line.batch_no,
                        )
                        if donor_batch is not None:
                            exp_raw = donor_batch["expiry_date"]
                            if isinstance(exp_raw, datetime):
                                expiry = exp_raw.date()
                            elif isinstance(exp_raw, str):
                                expiry = date.fromisoformat(exp_raw[:10])
                            else:
                                expiry = exp_raw
                        else:
                            expiry = reference_today + timedelta(days=180)

                    new_batch = BatchDocument(
                        _id=generate_id(),
                        facility_id=current_transfer.to_id,
                        medicine_id=current_transfer.medicine_id,
                        batch_no=line.batch_no,
                        quantity=line.quantity,
                        reserved=0,
                        expiry_date=expiry,
                    )
                    await db.execute(
                        f"""
                        INSERT INTO {Tables.BATCHES}
                            (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            new_batch.id,
                            new_batch.facility_id,
                            new_batch.medicine_id,
                            new_batch.batch_no,
                            new_batch.quantity,
                            new_batch.reserved,
                            new_batch.expiry_date,
                        ),
                    )

    assert updated_transfer_row is not None

    if action in (TransferAction.APPROVE, TransferAction.CANCEL, TransferAction.RECEIVE):
        await recalculate_risk_for_pair(db, initial_transfer.to_id, initial_transfer.medicine_id)
        await recalculate_risk_for_pair(db, initial_transfer.from_id, initial_transfer.medicine_id)
        await recalculate_procurement_for_pair(db, initial_transfer.to_id, initial_transfer.medicine_id)
        await recalculate_procurement_for_pair(db, initial_transfer.from_id, initial_transfer.medicine_id)

    return await _enrich_transfer(db, current_user, updated_transfer_row)
