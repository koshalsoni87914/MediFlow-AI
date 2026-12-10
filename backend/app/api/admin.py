from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import require_admin
from app.core.database import DatabaseSession, UniqueConstraintError, get_db
from app.core.indexes import Tables, generate_id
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
from app.services.common import find_row_by_id, paginate_sql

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
    db: DatabaseSession = Depends(get_db),
) -> PaginatedResponse[UserResponse]:
    """List users with optional role/search filters and pagination."""
    clauses: list[str] = []
    params: list[Any] = []
    if role is not None:
        clauses.append("role = %s")
        params.append(role.value)
    if search and search.strip():
        pat = f"%{search.strip()}%"
        clauses.append("(LOWER(name) LIKE LOWER(%s) OR LOWER(email) LIKE LOWER(%s))")
        params.extend([pat, pat])

    rows, total, pages = await paginate_sql(
        db,
        Tables.USERS,
        where_clauses=clauses,
        params=params,
        order_by="name ASC",
        page=page,
        page_size=page_size,
    )
    items = [
        UserResponse.model_validate(UserDocument.model_validate(r).model_dump(by_alias=True))
        for r in rows
    ]
    return PaginatedResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: UserCreate,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> UserResponse:
    """Create a user account with hashed password."""
    if payload.role == UserRole.PHARMACIST.value:
        if not payload.facility_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pharmacist users must have a facility_id",
            )
        if await find_row_by_id(db, Tables.FACILITIES, payload.facility_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Assigned facility not found"
            )

    user = UserDocument(
        _id=generate_id(),
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role=payload.role,
        facility_id=payload.facility_id if payload.role == UserRole.PHARMACIST.value else None,
    )
    try:
        created = await db.fetch_one(
            f"""
            INSERT INTO {Tables.USERS} (id, name, email, password_hash, role, facility_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                user.id,
                user.name,
                user.email,
                user.password_hash,
                user.role,
                user.facility_id,
            ),
        )
    except UniqueConstraintError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email is already registered"
        ) from exc

    return UserResponse.model_validate(
        UserDocument.model_validate(created).model_dump(by_alias=True)
    )


@router.patch("/users/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    payload: UserUpdate,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> UserResponse:
    """Update a user's profile, role, facility assignment, or password."""
    existing = await find_row_by_id(db, Tables.USERS, user_id)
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
        if await find_row_by_id(db, Tables.FACILITIES, target_facility) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Assigned facility not found"
            )
    elif "role" in updates:
        updates["facility_id"] = None

    if not updates:
        return UserResponse.model_validate(
            UserDocument.model_validate(existing).model_dump(by_alias=True)
        )

    set_clause = ", ".join(f"{col} = %s" for col in updates)
    try:
        updated = await db.fetch_one(
            f"UPDATE {Tables.USERS} SET {set_clause} WHERE id = %s RETURNING *",
            (*updates.values(), existing["id"]),
        )
    except UniqueConstraintError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email is already registered"
        ) from exc

    return UserResponse.model_validate(
        UserDocument.model_validate(updated).model_dump(by_alias=True)
    )


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: str,
    current_admin: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> None:
    """Delete a user account."""
    existing = await find_row_by_id(db, Tables.USERS, user_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if str(existing["id"]) == current_admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delete your own account"
        )

    await db.execute(f"DELETE FROM {Tables.USERS} WHERE id = %s", (existing["id"],))


# ---------------------------------------------------------------------------
# Facilities
# ---------------------------------------------------------------------------


@router.post("/facilities", response_model=FacilityResponse, status_code=status.HTTP_201_CREATED)
async def create_facility(
    payload: FacilityCreate,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> FacilityResponse:
    """Create a healthcare facility."""
    doc = FacilityDocument(_id=generate_id(), **payload.model_dump())
    try:
        created = await db.fetch_one(
            f"""
            INSERT INTO {Tables.FACILITIES} (id, name, type, latitude, longitude, has_cold_storage)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (doc.id, doc.name, doc.type, doc.latitude, doc.longitude, doc.has_cold_storage),
        )
    except UniqueConstraintError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Facility name already exists"
        ) from exc

    return FacilityResponse.model_validate(created)


@router.patch("/facilities/{facility_id}", response_model=FacilityResponse)
async def update_facility(
    facility_id: str,
    payload: FacilityUpdate,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> FacilityResponse:
    """Update a healthcare facility."""
    existing = await find_row_by_id(db, Tables.FACILITIES, facility_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Facility not found")

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return FacilityResponse.model_validate(existing)

    set_clause = ", ".join(f"{col} = %s" for col in updates)
    try:
        updated = await db.fetch_one(
            f"UPDATE {Tables.FACILITIES} SET {set_clause} WHERE id = %s RETURNING *",
            (*updates.values(), existing["id"]),
        )
    except UniqueConstraintError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Facility name already exists"
        ) from exc

    return FacilityResponse.model_validate(updated)


@router.delete("/facilities/{facility_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_facility(
    facility_id: str,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> None:
    """Delete a healthcare facility if no batches or users reference it."""
    existing = await find_row_by_id(db, Tables.FACILITIES, facility_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Facility not found")
    fid = str(existing["id"])
    if await db.fetch_one(f"SELECT id FROM {Tables.BATCHES} WHERE facility_id = %s LIMIT 1", (fid,)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete facility with existing inventory batches",
        )
    if await db.fetch_one(f"SELECT id FROM {Tables.USERS} WHERE facility_id = %s LIMIT 1", (fid,)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete facility assigned to existing users",
        )
    await db.execute(f"DELETE FROM {Tables.FACILITIES} WHERE id = %s", (fid,))


# ---------------------------------------------------------------------------
# Medicines
# ---------------------------------------------------------------------------


@router.post("/medicines", response_model=MedicineResponse, status_code=status.HTTP_201_CREATED)
async def create_medicine(
    payload: MedicineCreate,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> MedicineResponse:
    """Create an essential medicine catalog item."""
    doc = MedicineDocument(_id=generate_id(), **payload.model_dump())
    try:
        created = await db.fetch_one(
            f"""
            INSERT INTO {Tables.MEDICINES}
                (id, name, form, unit, pack_size, cold_chain, lead_time_days)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                doc.id,
                doc.name,
                doc.form,
                doc.unit,
                doc.pack_size,
                doc.cold_chain,
                doc.lead_time_days,
            ),
        )
    except UniqueConstraintError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Medicine name already exists"
        ) from exc

    return MedicineResponse.model_validate(created)


@router.patch("/medicines/{medicine_id}", response_model=MedicineResponse)
async def update_medicine(
    medicine_id: str,
    payload: MedicineUpdate,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> MedicineResponse:
    """Update a medicine catalog item."""
    existing = await find_row_by_id(db, Tables.MEDICINES, medicine_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found")

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return MedicineResponse.model_validate(existing)

    set_clause = ", ".join(f"{col} = %s" for col in updates)
    try:
        updated = await db.fetch_one(
            f"UPDATE {Tables.MEDICINES} SET {set_clause} WHERE id = %s RETURNING *",
            (*updates.values(), existing["id"]),
        )
    except UniqueConstraintError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Medicine name already exists"
        ) from exc

    return MedicineResponse.model_validate(updated)


@router.delete("/medicines/{medicine_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_medicine(
    medicine_id: str,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> None:
    """Delete a medicine catalog item if no batches reference it."""
    existing = await find_row_by_id(db, Tables.MEDICINES, medicine_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found")
    mid = str(existing["id"])
    if await db.fetch_one(f"SELECT id FROM {Tables.BATCHES} WHERE medicine_id = %s LIMIT 1", (mid,)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete medicine with existing inventory batches",
        )
    await db.execute(f"DELETE FROM {Tables.MEDICINES} WHERE id = %s", (mid,))


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@router.get("/settings", response_model=SettingsResponse)
async def get_settings(
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> SettingsResponse:
    """Return platform analysis threshold settings."""
    row = await db.fetch_one(f"SELECT * FROM {Tables.SETTINGS} LIMIT 1")
    if row is None:
        defaults = SettingsDocument()
        return SettingsResponse(**defaults.model_dump())
    return SettingsResponse.model_validate(row)


@router.put("/settings", response_model=SettingsResponse)
async def update_settings(
    payload: SettingsUpdate,
    _: UserDocument = Depends(require_admin),
    db: DatabaseSession = Depends(get_db),
) -> SettingsResponse:
    """Update platform analysis threshold settings."""
    existing = await db.fetch_one(f"SELECT * FROM {Tables.SETTINGS} LIMIT 1")
    updates = payload.model_dump(exclude_unset=True)

    if existing is None:
        doc = SettingsDocument(_id=generate_id(), **updates)
        created = await db.fetch_one(
            f"""
            INSERT INTO {Tables.SETTINGS} (
                id, safety_days, max_distance_km, min_shelf_life_days,
                review_days, donor_surplus_horizon_days, critical_days, watch_buffer_days
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                doc.id,
                doc.safety_days,
                doc.max_distance_km,
                doc.min_shelf_life_days,
                doc.review_days,
                doc.donor_surplus_horizon_days,
                doc.critical_days,
                doc.watch_buffer_days,
            ),
        )
        return SettingsResponse.model_validate(created)

    if not updates:
        return SettingsResponse.model_validate(existing)

    set_clause = ", ".join(f"{col} = %s" for col in updates)
    updated = await db.fetch_one(
        f"UPDATE {Tables.SETTINGS} SET {set_clause} WHERE id = %s RETURNING *",
        (*updates.values(), existing["id"]),
    )
    return SettingsResponse.model_validate(updated)
