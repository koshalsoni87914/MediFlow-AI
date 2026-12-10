import csv
import io
from datetime import date
from typing import Any

from fastapi import HTTPException, status
from pydantic import ValidationError

from app.api.deps import assert_facility_access
from app.core.database import DatabaseSession
from app.core.indexes import Tables, generate_id
from app.models import BatchDocument, ConsumptionDocument, UserDocument, UserRole
from app.schemas.inventory import CsvRowError, CsvUploadResponse, StockUpdateRequest
from app.services.common import find_row_by_id


def _parse_csv_rows(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """Decode UTF-8 CSV bytes and return normalized headers and rows."""
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV file is empty")

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CSV file must be valid UTF-8 text",
        ) from exc

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV header row is missing")

    headers = [h.strip().lower() for h in reader.fieldnames if h is not None]
    rows: list[dict[str, str]] = []
    for raw_row in reader:
        normalized_row = {
            (k.strip().lower() if k is not None else ""): (v.strip() if v is not None else "")
            for k, v in raw_row.items()
        }
        if any(val != "" for val in normalized_row.values()):
            rows.append(normalized_row)

    return headers, rows


def _parse_bool(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in {"true", "1", "yes", "y"}:
        return True
    if lowered in {"false", "0", "no", "n", ""}:
        return False
    raise ValueError(f"Invalid boolean value '{value}'")


def _parse_iso_date(value: str, field_name: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{field_name} must be YYYY-MM-DD (got '{value}')") from exc


async def _load_lookup_maps(
    db: DatabaseSession,
) -> tuple[dict[str, str], dict[str, str]]:
    """Return lookup maps from id or lowercase name -> canonical table `id`."""
    facilities = await db.fetch_all(f"SELECT id, name FROM {Tables.FACILITIES}")
    medicines = await db.fetch_all(f"SELECT id, name FROM {Tables.MEDICINES}")

    fac_map: dict[str, str] = {}
    for fac in facilities:
        fid = str(fac["id"])
        fac_map[fid] = fid
        fac_map[str(fac["name"]).strip().lower()] = fid

    med_map: dict[str, str] = {}
    for med in medicines:
        mid = str(med["id"])
        med_map[mid] = mid
        med_map[str(med["name"]).strip().lower()] = mid

    return fac_map, med_map


def _resolve_ref(
    row: dict[str, str],
    id_col: str,
    name_col: str,
    lookup: dict[str, str],
    label: str,
) -> str:
    raw = row.get(id_col) or row.get(name_col) or ""
    if not raw:
        raise ValueError(f"Missing {label}")
    resolved = lookup.get(raw) or lookup.get(raw.strip().lower())
    if not resolved:
        raise ValueError(f"Unknown {label} '{raw}'")
    return resolved


def _require_columns(headers: list[str], required_groups: list[tuple[str, ...]]) -> None:
    header_set = set(headers)
    missing: list[str] = []
    for group in required_groups:
        if not any(col in header_set for col in group):
            missing.append("/".join(group))
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Missing required CSV column(s): {', '.join(missing)}",
        )


async def process_inventory_csv(
    db: DatabaseSession,
    current_user: UserDocument,
    content: bytes,
) -> CsvUploadResponse:
    """Validate and idempotently upsert batch stock rows from a CSV file."""
    headers, rows = _parse_csv_rows(content)
    _require_columns(
        headers,
        [
            ("facility", "facility_id"),
            ("medicine", "medicine_id"),
            ("batch_no",),
            ("quantity",),
            ("expiry_date",),
        ],
    )

    fac_map, med_map = await _load_lookup_maps(db)
    has_reserved_col = "reserved" in set(headers)

    inserted = 0
    updated = 0
    errors: list[CsvRowError] = []

    for idx, row in enumerate(rows, start=2):
        try:
            facility_id = _resolve_ref(row, "facility_id", "facility", fac_map, "facility")
        except ValueError as exc:
            errors.append(
                CsvRowError(
                    row=idx,
                    field="facility",
                    value=row.get("facility_id") or row.get("facility"),
                    message=str(exc),
                )
            )
            continue

        if current_user.role == UserRole.PHARMACIST.value and facility_id != current_user.facility_id:
            errors.append(
                CsvRowError(
                    row=idx,
                    field="facility",
                    value=row.get("facility_id") or row.get("facility"),
                    message="Pharmacists can only upload inventory for their own facility",
                )
            )
            continue

        try:
            medicine_id = _resolve_ref(row, "medicine_id", "medicine", med_map, "medicine")
        except ValueError as exc:
            errors.append(
                CsvRowError(
                    row=idx,
                    field="medicine",
                    value=row.get("medicine_id") or row.get("medicine"),
                    message=str(exc),
                )
            )
            continue

        raw_qty = row.get("quantity", "")
        try:
            quantity = int(raw_qty)
        except ValueError:
            errors.append(
                CsvRowError(row=idx, field="quantity", value=raw_qty, message="quantity must be an integer")
            )
            continue

        raw_reserved = row.get("reserved", "") if has_reserved_col else "0"
        try:
            reserved = int(raw_reserved) if raw_reserved != "" else 0
        except ValueError:
            errors.append(
                CsvRowError(row=idx, field="reserved", value=raw_reserved, message="reserved must be an integer")
            )
            continue

        raw_expiry = row.get("expiry_date", "")
        try:
            expiry_date = _parse_iso_date(raw_expiry, "expiry_date")
        except ValueError as exc:
            errors.append(CsvRowError(row=idx, field="expiry_date", value=raw_expiry, message=str(exc)))
            continue

        try:
            batch_doc = BatchDocument(
                facility_id=facility_id,
                medicine_id=medicine_id,
                batch_no=row.get("batch_no", ""),
                quantity=quantity,
                reserved=reserved,
                expiry_date=expiry_date,
            )
        except ValidationError as exc:
            first_err = exc.errors()[0]
            field_loc = str(first_err["loc"][0]) if first_err.get("loc") else None
            errors.append(
                CsvRowError(
                    row=idx,
                    field=field_loc,
                    value=row.get(field_loc or "", None),
                    message=first_err.get("msg", "Invalid batch row"),
                )
            )
            continue

        existing = await db.fetch_one(
            f"""
            SELECT id, reserved FROM {Tables.BATCHES}
            WHERE facility_id = %s AND medicine_id = %s AND batch_no = %s
            """,
            (batch_doc.facility_id, batch_doc.medicine_id, batch_doc.batch_no),
        )

        if has_reserved_col and row.get("reserved", "") != "":
            await db.execute(
                f"""
                INSERT INTO {Tables.BATCHES}
                    (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (facility_id, medicine_id, batch_no)
                DO UPDATE SET
                    quantity = EXCLUDED.quantity,
                    reserved = EXCLUDED.reserved,
                    expiry_date = EXCLUDED.expiry_date
                """,
                (
                    generate_id(),
                    batch_doc.facility_id,
                    batch_doc.medicine_id,
                    batch_doc.batch_no,
                    batch_doc.quantity,
                    batch_doc.reserved,
                    batch_doc.expiry_date,
                ),
            )
        else:
            if existing is not None and int(existing.get("reserved", 0)) > batch_doc.quantity:
                errors.append(
                    CsvRowError(
                        row=idx,
                        field="quantity",
                        value=str(batch_doc.quantity),
                        message=(
                            f"quantity ({batch_doc.quantity}) cannot be less than "
                            f"existing reserved stock ({existing.get('reserved', 0)})"
                        ),
                    )
                )
                continue

            await db.execute(
                f"""
                INSERT INTO {Tables.BATCHES}
                    (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
                VALUES (%s, %s, %s, %s, %s, 0, %s)
                ON CONFLICT (facility_id, medicine_id, batch_no)
                DO UPDATE SET
                    quantity = EXCLUDED.quantity,
                    expiry_date = EXCLUDED.expiry_date
                """,
                (
                    generate_id(),
                    batch_doc.facility_id,
                    batch_doc.medicine_id,
                    batch_doc.batch_no,
                    batch_doc.quantity,
                    batch_doc.expiry_date,
                ),
            )

        if existing is None:
            inserted += 1
        else:
            updated += 1

    return CsvUploadResponse(
        total_rows=len(rows),
        inserted=inserted,
        updated=updated,
        skipped=len(errors),
        errors=errors,
    )


async def process_consumption_csv(
    db: DatabaseSession,
    current_user: UserDocument,
    content: bytes,
) -> CsvUploadResponse:
    """Validate and idempotently upsert daily consumption rows from a CSV file."""
    headers, rows = _parse_csv_rows(content)
    _require_columns(
        headers,
        [
            ("facility", "facility_id"),
            ("medicine", "medicine_id"),
            ("date",),
            ("quantity",),
        ],
    )

    fac_map, med_map = await _load_lookup_maps(db)

    inserted = 0
    updated = 0
    errors: list[CsvRowError] = []

    for idx, row in enumerate(rows, start=2):
        try:
            facility_id = _resolve_ref(row, "facility_id", "facility", fac_map, "facility")
        except ValueError as exc:
            errors.append(
                CsvRowError(
                    row=idx,
                    field="facility",
                    value=row.get("facility_id") or row.get("facility"),
                    message=str(exc),
                )
            )
            continue

        if current_user.role == UserRole.PHARMACIST.value and facility_id != current_user.facility_id:
            errors.append(
                CsvRowError(
                    row=idx,
                    field="facility",
                    value=row.get("facility_id") or row.get("facility"),
                    message="Pharmacists can only upload consumption for their own facility",
                )
            )
            continue

        try:
            medicine_id = _resolve_ref(row, "medicine_id", "medicine", med_map, "medicine")
        except ValueError as exc:
            errors.append(
                CsvRowError(
                    row=idx,
                    field="medicine",
                    value=row.get("medicine_id") or row.get("medicine"),
                    message=str(exc),
                )
            )
            continue

        raw_date = row.get("date", "")
        try:
            record_date = _parse_iso_date(raw_date, "date")
        except ValueError as exc:
            errors.append(CsvRowError(row=idx, field="date", value=raw_date, message=str(exc)))
            continue

        raw_qty = row.get("quantity", "")
        try:
            quantity = float(raw_qty)
        except ValueError:
            errors.append(
                CsvRowError(row=idx, field="quantity", value=raw_qty, message="quantity must be a number")
            )
            continue

        raw_oos = row.get("stocked_out", "false")
        try:
            stocked_out = _parse_bool(raw_oos)
        except ValueError as exc:
            errors.append(CsvRowError(row=idx, field="stocked_out", value=raw_oos, message=str(exc)))
            continue

        try:
            cons_doc = ConsumptionDocument(
                facility_id=facility_id,
                medicine_id=medicine_id,
                date=record_date,
                quantity=quantity,
                stocked_out=stocked_out,
            )
        except ValidationError as exc:
            first_err = exc.errors()[0]
            field_loc = str(first_err["loc"][0]) if first_err.get("loc") else None
            errors.append(
                CsvRowError(
                    row=idx,
                    field=field_loc,
                    value=row.get(field_loc or "", None),
                    message=first_err.get("msg", "Invalid consumption row"),
                )
            )
            continue

        existing = await db.fetch_one(
            f"""
            SELECT id FROM {Tables.CONSUMPTION}
            WHERE facility_id = %s AND medicine_id = %s AND date = %s
            """,
            (cons_doc.facility_id, cons_doc.medicine_id, cons_doc.date),
        )
        await db.execute(
            f"""
            INSERT INTO {Tables.CONSUMPTION}
                (id, facility_id, medicine_id, date, quantity, stocked_out)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (facility_id, medicine_id, date)
            DO UPDATE SET
                quantity = EXCLUDED.quantity,
                stocked_out = EXCLUDED.stocked_out
            """,
            (
                generate_id(),
                cons_doc.facility_id,
                cons_doc.medicine_id,
                cons_doc.date,
                cons_doc.quantity,
                cons_doc.stocked_out,
            ),
        )
        if existing is None:
            inserted += 1
        else:
            updated += 1

    return CsvUploadResponse(
        total_rows=len(rows),
        inserted=inserted,
        updated=updated,
        skipped=len(errors),
        errors=errors,
    )


async def update_batch_stock_atomically(
    db: DatabaseSession,
    current_user: UserDocument,
    batch_id: str,
    payload: StockUpdateRequest,
) -> BatchDocument:
    """Atomically update batch stock quantity and/or expiry date."""
    existing = await find_row_by_id(db, Tables.BATCHES, batch_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found")

    assert_facility_access(current_user, str(existing["facility_id"]))

    if payload.quantity is not None:
        sets = ["quantity = %s"]
        params: list[Any] = [payload.quantity]
        if payload.expiry_date is not None:
            sets.append("expiry_date = %s")
            params.append(payload.expiry_date)
        params.extend([existing["id"], payload.quantity])
        updated_row = await db.fetch_one(
            f"UPDATE {Tables.BATCHES} SET {', '.join(sets)} WHERE id = %s AND reserved <= %s RETURNING *",
            params,
        )
        if updated_row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Stock quantity cannot be less than reserved stock",
            )
        return BatchDocument.model_validate(updated_row)

    if payload.quantity_delta is not None:
        delta = payload.quantity_delta
        sets = ["quantity = quantity + %s"]
        params = [delta]
        if payload.expiry_date is not None:
            sets.append("expiry_date = %s")
            params.append(payload.expiry_date)
        params.extend([existing["id"], delta, delta])
        updated_row = await db.fetch_one(
            f"""
            UPDATE {Tables.BATCHES}
            SET {', '.join(sets)}
            WHERE id = %s AND (quantity + %s) >= 0 AND (quantity + %s) >= reserved
            RETURNING *
            """,
            params,
        )
        if updated_row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Stock update would make quantity negative or less than reserved stock",
            )
        return BatchDocument.model_validate(updated_row)

    updated_row = await db.fetch_one(
        f"UPDATE {Tables.BATCHES} SET expiry_date = %s WHERE id = %s RETURNING *",
        (payload.expiry_date, existing["id"]),
    )
    return BatchDocument.model_validate(updated_row)
