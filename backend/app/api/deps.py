from collections.abc import Callable
from typing import Any

from bson import ObjectId
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.asynchronous.database import AsyncDatabase

from app.core.database import get_db
from app.core.indexes import Collections
from app.core.security import TokenAuthError, decode_access_token
from app.models import TransferDocument, UserDocument, UserRole

bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncDatabase = Depends(get_db),
) -> UserDocument:
    """Authenticate the caller from an expiring Bearer JWT and load their user record."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise _unauthorized("Authentication required")

    try:
        payload = decode_access_token(credentials.credentials)
    except TokenAuthError as exc:
        raise _unauthorized(str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication is not configured",
        ) from exc

    users_col = db[Collections.USERS]
    user_doc = await users_col.find_one({"_id": payload.sub})
    if user_doc is None and ObjectId.is_valid(payload.sub):
        user_doc = await users_col.find_one({"_id": ObjectId(payload.sub)})

    if user_doc is None:
        raise _unauthorized("User account not found")

    return UserDocument.model_validate(user_doc)


def require_roles(*allowed_roles: UserRole) -> Callable[..., Any]:
    """Dependency factory enforcing that the authenticated user holds one of the allowed roles."""
    allowed_values = {role.value for role in allowed_roles}

    async def _role_guard(current_user: UserDocument = Depends(get_current_user)) -> UserDocument:
        if current_user.role not in allowed_values:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return current_user

    return _role_guard


require_admin = require_roles(UserRole.ADMIN)
require_district_officer = require_roles(UserRole.DISTRICT_OFFICER)
require_pharmacist = require_roles(UserRole.PHARMACIST)
require_officer_or_admin = require_roles(UserRole.DISTRICT_OFFICER, UserRole.ADMIN)
require_any_authenticated = require_roles(
    UserRole.ADMIN,
    UserRole.DISTRICT_OFFICER,
    UserRole.PHARMACIST,
)


def assert_facility_access(user: UserDocument, facility_id: str) -> None:
    """Ensure pharmacists can only access their assigned facility."""
    if user.role in (UserRole.ADMIN.value, UserRole.DISTRICT_OFFICER.value):
        return
    if user.role == UserRole.PHARMACIST.value:
        if not user.facility_id or user.facility_id != facility_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Pharmacists can only access their own facility",
            )
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Insufficient permissions",
    )


async def require_facility_access(
    facility_id: str,
    current_user: UserDocument = Depends(get_current_user),
) -> UserDocument:
    """FastAPI dependency enforcing facility access for path/query facility_id."""
    assert_facility_access(current_user, facility_id)
    return current_user


def assert_transfer_access(
    user: UserDocument,
    transfer: TransferDocument | dict[str, Any],
) -> None:
    """Ensure pharmacists can only access transfers where their facility is donor or receiver."""
    if user.role in (UserRole.ADMIN.value, UserRole.DISTRICT_OFFICER.value):
        return

    if isinstance(transfer, TransferDocument):
        from_id = transfer.from_id
        to_id = transfer.to_id
    else:
        from_id = transfer.get("from_id")
        to_id = transfer.get("to_id")

    if user.role == UserRole.PHARMACIST.value:
        if not user.facility_id or user.facility_id not in (from_id, to_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Pharmacists can only access transfers linked to their facility",
            )
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Insufficient permissions",
    )


def facility_scope_filter(user: UserDocument, facility_id: str | None = None) -> dict[str, Any]:
    """Return a MongoDB filter scoping queries to the user's permitted facility."""
    if facility_id is not None:
        assert_facility_access(user, facility_id)
        return {"facility_id": facility_id}

    if user.role == UserRole.PHARMACIST.value:
        if not user.facility_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Pharmacist account is not assigned to a facility",
            )
        return {"facility_id": user.facility_id}

    return {}


def transfer_scope_filter(user: UserDocument) -> dict[str, Any]:
    """Return a MongoDB filter scoping transfers to those linked to a pharmacist's facility."""
    if user.role == UserRole.PHARMACIST.value:
        if not user.facility_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Pharmacist account is not assigned to a facility",
            )
        return {"$or": [{"from_id": user.facility_id}, {"to_id": user.facility_id}]}

    return {}
