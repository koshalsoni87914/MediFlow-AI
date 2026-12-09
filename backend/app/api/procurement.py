import csv
import io

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import require_officer_or_admin
from app.core.database import get_db
from app.models import UserDocument
from app.schemas import PaginatedResponse, ProcurementItemResponse
from app.services.analysis_service import list_procurement_plan

router = APIRouter(tags=["procurement"])


@router.get("/procurement", response_model=PaginatedResponse[ProcurementItemResponse])
async def get_procurement(
    facility_id: str | None = Query(default=None),
    medicine_id: str | None = Query(default=None),
    overdue_only: bool = Query(default=False),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: UserDocument = Depends(require_officer_or_admin),
    db: AsyncDatabase = Depends(get_db),
) -> PaginatedResponse[ProcurementItemResponse]:
    """List purchase recommendations sorted by order-by urgency."""
    items, total, pages = await list_procurement_plan(
        db,
        facility_id=facility_id,
        medicine_id=medicine_id,
        overdue_only=overdue_only,
        search=search,
        page=page,
        page_size=page_size,
    )
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


def _csv_safe(value: object) -> object:
    """Prevent spreadsheet formula injection on exported text cells."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


@router.get("/procurement/export")
async def export_procurement_csv(
    facility_id: str | None = Query(default=None),
    medicine_id: str | None = Query(default=None),
    overdue_only: bool = Query(default=False),
    search: str | None = Query(default=None),
    _: UserDocument = Depends(require_officer_or_admin),
    db: AsyncDatabase = Depends(get_db),
) -> StreamingResponse:
    """Export purchase recommendations as a downloadable CSV file."""
    items, _, _ = await list_procurement_plan(
        db,
        facility_id=facility_id,
        medicine_id=medicine_id,
        overdue_only=overdue_only,
        search=search,
        page=1,
        page_size=5000,
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "facility",
            "medicine",
            "quantity",
            "unit",
            "pack_size",
            "lead_time_days",
            "order_by",
            "order_by_label",
            "usable_stock",
            "incoming_orders_qty",
            "approved_inbound_qty",
        ]
    )
    for item in items:
        writer.writerow(
            [
                _csv_safe(item.facility_name or item.facility_id),
                _csv_safe(item.medicine_name or item.medicine_id),
                item.quantity,
                _csv_safe(item.medicine_unit or ""),
                item.pack_size or "",
                item.lead_time_days if item.lead_time_days is not None else "",
                item.order_by.isoformat(),
                item.order_by_label,
                item.usable_stock,
                item.incoming_orders_qty,
                item.approved_inbound_qty,
            ]
        )

    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="procurement_plan.csv"'},
    )
