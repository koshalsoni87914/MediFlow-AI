from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import require_any_authenticated
from app.core.database import DatabaseSession, get_db
from app.core.indexes import Tables
from app.models import UserDocument
from app.schemas import FacilityResponse, MedicineResponse, PaginatedResponse
from app.services.common import paginate_sql

router = APIRouter(tags=["reference"])


@router.get("/facilities", response_model=PaginatedResponse[FacilityResponse])
async def list_facilities(
    search: str | None = Query(default=None),
    type: str | None = Query(default=None),
    has_cold_storage: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: UserDocument = Depends(require_any_authenticated),
    db: DatabaseSession = Depends(get_db),
) -> PaginatedResponse[FacilityResponse]:
    """List healthcare facilities with optional filtering and pagination."""
    clauses: list[str] = []
    params: list[Any] = []
    if search and search.strip():
        clauses.append("LOWER(name) LIKE LOWER(%s)")
        params.append(f"%{search.strip()}%")
    if type and type.strip():
        clauses.append("type = %s")
        params.append(type.strip())
    if has_cold_storage is not None:
        clauses.append("has_cold_storage = %s")
        params.append(has_cold_storage)

    rows, total, pages = await paginate_sql(
        db,
        Tables.FACILITIES,
        where_clauses=clauses,
        params=params,
        order_by="name ASC",
        page=page,
        page_size=page_size,
    )
    items = [FacilityResponse.model_validate(row) for row in rows]
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


@router.get("/medicines", response_model=PaginatedResponse[MedicineResponse])
async def list_medicines(
    search: str | None = Query(default=None),
    cold_chain: bool | None = Query(default=None),
    form: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: UserDocument = Depends(require_any_authenticated),
    db: DatabaseSession = Depends(get_db),
) -> PaginatedResponse[MedicineResponse]:
    """List essential medicines with optional filtering and pagination."""
    clauses: list[str] = []
    params: list[Any] = []
    if search and search.strip():
        pat = f"%{search.strip()}%"
        clauses.append("(LOWER(name) LIKE LOWER(%s) OR LOWER(form) LIKE LOWER(%s))")
        params.extend([pat, pat])
    if cold_chain is not None:
        clauses.append("cold_chain = %s")
        params.append(cold_chain)
    if form and form.strip():
        clauses.append("form = %s")
        params.append(form.strip())

    rows, total, pages = await paginate_sql(
        db,
        Tables.MEDICINES,
        where_clauses=clauses,
        params=params,
        order_by="name ASC",
        page=page,
        page_size=page_size,
    )
    items = [MedicineResponse.model_validate(row) for row in rows]
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)
