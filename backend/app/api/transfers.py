from fastapi import APIRouter, Body, Depends, Query
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import require_any_authenticated
from app.core.database import get_db
from app.models import TransferStatus, UserDocument
from app.schemas import (
    PaginatedResponse,
    TransferAction,
    TransferActionRequest,
    TransferItemResponse,
)
from app.services.transfer_service import execute_transfer_action, list_transfers

router = APIRouter(tags=["transfers"])


@router.get("/transfers", response_model=PaginatedResponse[TransferItemResponse])
async def get_transfers(
    status: TransferStatus | None = Query(default=None),
    facility_id: str | None = Query(default=None),
    medicine_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    current_user: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> PaginatedResponse[TransferItemResponse]:
    """List transfers scoped by role with filtering, pagination, and permitted actions."""
    items, total, pages = await list_transfers(
        db,
        current_user,
        status_filter=status,
        facility_id=facility_id,
        medicine_id=medicine_id,
        search=search,
        page=page,
        page_size=page_size,
    )
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


@router.post("/transfers/{transfer_id}/{action}", response_model=TransferItemResponse)
async def perform_transfer_action(
    transfer_id: str,
    action: TransferAction,
    payload: TransferActionRequest | None = Body(default=None),
    current_user: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> TransferItemResponse:
    """Execute approve, reject, cancel, dispatch, or receive on a transfer atomically."""
    note = payload.note if payload else None
    return await execute_transfer_action(db, current_user, transfer_id, action, note=note)
