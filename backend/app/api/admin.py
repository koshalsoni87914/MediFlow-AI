import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pymongo import ASCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.api.deps import require_admin
from app.core.database import get_db
from app.core.indexes import Collections
from app.core.security import hash_password
from app.models import (
    FacilityDocument,
    MedicineDocument,
    SettingsDocument,
    UserDocument,
    UserRole,
)
from app.schemas import (
    FacilityCreate,
    FacilityResponse,
    FacilityUpdate,
    MedicineCreate,
    MedicineResponse,
    MedicineUpdate,
    PaginatedResponse,
    SettingsResponse,
    SettingsUpdate,
    UserCreate,
    UserResponse,
    UserUpdate,
)
from app.services.common import find_doc_by_id, paginate_query

router = APIRouter(prefix="/admin", tags=["admin"])


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


@router.get("/users", response_model=PaginatedResponse[UserResponse])
async def list_users(
    role: UserRole | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> PaginatedResponse[UserResponse]:
    """List users with optional role/search filters and pagination."""
    query: dict[str, Any] = {}
    if role is not None:
        query["role"] = role.value
    if search and search.strip():
        pattern = re.escape(search.strip())
        query["$or"] = [
            {"name": {"$regex": pattern, "$options": "i"}},
            {"email": {"$regex": pattern, "$options": "i"}},
        ]

    docs, total, pages = await paginate_query(
        db[Collections.USERS],
        query,
        sort=[("name", ASCENDING)],
        page=page,
        page_size=page_size,
    )
    items = [UserResponse.model_validate(UserDocument.model_validate(d).model_dump(by_alias=True)) for d in docs]
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> UserResponse:
    """Create a user account with hashed password."""
    if payload.role == UserRole.PHARMACIST.value:
        if not payload.facility_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pharmacist users must have a facility_id",
            )
        if await find_doc_by_id(db[Collections.FACILITIES], payload.facility_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assigned facility not found")

    user = UserDocument(
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role=payload.role,
        facility_id=payload.facility_id if payload.role == UserRole.PHARMACIST.value else None,
    )
    try:
        res = await db[Collections.USERS].insert_one(user.to_mongo())
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered") from exc

    created = await db[Collections.USERS].find_one({"_id": res.inserted_id})
    return UserResponse.model_validate(UserDocument.model_validate(created).model_dump(by_alias=True))


@router.patch("/users/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    payload: UserUpdate,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> UserResponse:
    """Update a user's profile, role, facility assignment, or password."""
    existing = await find_doc_by_id(db[Collections.USERS], user_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    updates = payload.model_dump(exclude_unset=True)
    if "password" in updates:
        raw_pw = updates.pop("password")
        if raw_pw is not None:
            updates["password_hash"] = hash_password(raw_pw)

    target_role = updates.get("role", existing["role"])
    target_facility = updates.get("facility_id", existing.get("facility_id"))
    if target_role == UserRole.PHARMACIST.value:
        if not target_facility:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pharmacist users must have a facility_id",
            )
        if await find_doc_by_id(db[Collections.FACILITIES], target_facility) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assigned facility not found")
    elif "role" in updates:
        updates["facility_id"] = None

    if not updates:
        return UserResponse.model_validate(UserDocument.model_validate(existing).model_dump(by_alias=True))

    try:
        updated = await db[Collections.USERS].find_one_and_update(
            {"_id": existing["_id"]},
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered") from exc

    return UserResponse.model_validate(UserDocument.model_validate(updated).model_dump(by_alias=True))


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: str,
    current_admin: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> None:
    """Delete a user account."""
    existing = await find_doc_by_id(db[Collections.USERS], user_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if str(existing["_id"]) == current_admin.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete your own account")

    await db[Collections.USERS].delete_one({"_id": existing["_id"]})


# ---------------------------------------------------------------------------
# Facilities
# ---------------------------------------------------------------------------


@router.post("/facilities", response_model=FacilityResponse, status_code=status.HTTP_201_CREATED)
async def create_facility(
    payload: FacilityCreate,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> FacilityResponse:
    """Create a healthcare facility."""
    doc = FacilityDocument(**payload.model_dump())
    try:
        res = await db[Collections.FACILITIES].insert_one(doc.to_mongo())
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Facility name already exists") from exc

    created = await db[Collections.FACILITIES].find_one({"_id": res.inserted_id})
    return FacilityResponse.model_validate(created)


@router.patch("/facilities/{facility_id}", response_model=FacilityResponse)
async def update_facility(
    facility_id: str,
    payload: FacilityUpdate,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> FacilityResponse:
    """Update a healthcare facility."""
    existing = await find_doc_by_id(db[Collections.FACILITIES], facility_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Facility not found")

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return FacilityResponse.model_validate(existing)

    try:
        updated = await db[Collections.FACILITIES].find_one_and_update(
            {"_id": existing["_id"]},
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Facility name already exists") from exc

    return FacilityResponse.model_validate(updated)


@router.delete("/facilities/{facility_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_facility(
    facility_id: str,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> None:
    """Delete a healthcare facility if no batches or transfers reference it."""
    existing = await find_doc_by_id(db[Collections.FACILITIES], facility_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Facility not found")
    fid = str(existing["_id"])
    if await db[Collections.BATCHES].find_one({"facility_id": fid}) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete facility with existing inventory batches",
        )
    if await db[Collections.USERS].find_one({"facility_id": fid}) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete facility assigned to existing users",
        )
    await db[Collections.FACILITIES].delete_one({"_id": existing["_id"]})


# ---------------------------------------------------------------------------
# Medicines
# ---------------------------------------------------------------------------


@router.post("/medicines", response_model=MedicineResponse, status_code=status.HTTP_201_CREATED)
async def create_medicine(
    payload: MedicineCreate,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> MedicineResponse:
    """Create an essential medicine catalog item."""
    doc = MedicineDocument(**payload.model_dump())
    try:
        res = await db[Collections.MEDICINES].insert_one(doc.to_mongo())
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Medicine name already exists") from exc

    created = await db[Collections.MEDICINES].find_one({"_id": res.inserted_id})
    return MedicineResponse.model_validate(created)


@router.patch("/medicines/{medicine_id}", response_model=MedicineResponse)
async def update_medicine(
    medicine_id: str,
    payload: MedicineUpdate,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> MedicineResponse:
    """Update a medicine catalog item."""
    existing = await find_doc_by_id(db[Collections.MEDICINES], medicine_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found")

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return MedicineResponse.model_validate(existing)

    try:
        updated = await db[Collections.MEDICINES].find_one_and_update(
            {"_id": existing["_id"]},
            {"$set": updates},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Medicine name already exists") from exc

    return MedicineResponse.model_validate(updated)


@router.delete("/medicines/{medicine_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_medicine(
    medicine_id: str,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> None:
    """Delete a medicine catalog item if no batches reference it."""
    existing = await find_doc_by_id(db[Collections.MEDICINES], medicine_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found")
    mid = str(existing["_id"])
    if await db[Collections.BATCHES].find_one({"medicine_id": mid}) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete medicine with existing inventory batches",
        )
    await db[Collections.MEDICINES].delete_one({"_id": existing["_id"]})


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@router.get("/settings", response_model=SettingsResponse)
async def get_settings(
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> SettingsResponse:
    """Return platform analysis threshold settings."""
    doc = await db[Collections.SETTINGS].find_one({})
    if doc is None:
        defaults = SettingsDocument()
        return SettingsResponse(**defaults.model_dump())
    return SettingsResponse.model_validate(doc)


@router.put("/settings", response_model=SettingsResponse)
async def update_settings(
    payload: SettingsUpdate,
    _: UserDocument = Depends(require_admin),
    db: AsyncDatabase = Depends(get_db),
) -> SettingsResponse:
    """Update platform analysis threshold settings."""
    existing = await db[Collections.SETTINGS].find_one({})
    updates = payload.model_dump(exclude_unset=True)

    if existing is None:
        doc = SettingsDocument(**updates)
        res = await db[Collections.SETTINGS].insert_one(doc.to_mongo())
        created = await db[Collections.SETTINGS].find_one({"_id": res.inserted_id})
        return SettingsResponse.model_validate(created)

    if not updates:
        return SettingsResponse.model_validate(existing)

    updated = await db[Collections.SETTINGS].find_one_and_update(
        {"_id": existing["_id"]},
        {"$set": updates},
        return_document=ReturnDocument.AFTER,
    )
    return SettingsResponse.model_validate(updated)
