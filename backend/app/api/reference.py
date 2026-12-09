import re
from typing import Any

from fastapi import APIRouter, Depends, Query
from pymongo import ASCENDING
from pymongo.asynchronous.database import AsyncDatabase

from app.api.deps import require_any_authenticated
from app.core.database import get_db
from app.core.indexes import Collections
from app.models import UserDocument
from app.schemas import FacilityResponse, MedicineResponse, PaginatedResponse
from app.services.common import paginate_query

router = APIRouter(tags=["reference"])


@router.get("/facilities", response_model=PaginatedResponse[FacilityResponse])
async def list_facilities(
    search: str | None = Query(default=None),
    type: str | None = Query(default=None),
    has_cold_storage: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> PaginatedResponse[FacilityResponse]:
    """List healthcare facilities with optional filtering and pagination."""
    query: dict[str, Any] = {}
    if search and search.strip():
        query["name"] = {"$regex": re.escape(search.strip()), "$options": "i"}
    if type and type.strip():
        query["type"] = type.strip()
    if has_cold_storage is not None:
        query["has_cold_storage"] = has_cold_storage

    docs, total, pages = await paginate_query(
        db[Collections.FACILITIES],
        query,
        sort=[("name", ASCENDING)],
        page=page,
        page_size=page_size,
    )
    items = [FacilityResponse.model_validate(doc) for doc in docs]
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


@router.get("/medicines", response_model=PaginatedResponse[MedicineResponse])
async def list_medicines(
    search: str | None = Query(default=None),
    cold_chain: bool | None = Query(default=None),
    form: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: UserDocument = Depends(require_any_authenticated),
    db: AsyncDatabase = Depends(get_db),
) -> PaginatedResponse[MedicineResponse]:
    """List essential medicines with optional filtering and pagination."""
    query: dict[str, Any] = {}
    if search and search.strip():
        pattern = re.escape(search.strip())
        query["$or"] = [
            {"name": {"$regex": pattern, "$options": "i"}},
            {"form": {"$regex": pattern, "$options": "i"}},
        ]
    if cold_chain is not None:
        query["cold_chain"] = cold_chain
    if form and form.strip():
        query["form"] = form.strip()

    docs, total, pages = await paginate_query(
        db[Collections.MEDICINES],
        query,
        sort=[("name", ASCENDING)],
        page=page,
        page_size=page_size,
    )
    items = [MedicineResponse.model_validate(doc) for doc in docs]
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)
