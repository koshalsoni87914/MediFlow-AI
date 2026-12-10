from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import get_current_user
from app.core.database import DatabaseSession, get_db
from app.core.indexes import Tables
from app.core.security import create_access_token, verify_password
from app.models import UserDocument
from app.schemas import LoginRequest, TokenResponse, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
async def login(
    credentials: LoginRequest,
    db: DatabaseSession = Depends(get_db),
) -> TokenResponse:
    """Authenticate with email and password and return an expiring JWT."""
    user_row = await db.fetch_one(
        f"SELECT * FROM {Tables.USERS} WHERE email = %s",
        (credentials.email,),
    )
    if user_row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = UserDocument.model_validate(user_row)
    if not verify_password(credentials.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="User record is missing an identifier",
        )

    try:
        token, expires_in = create_access_token(
            subject=user.id,
            role=user.role,
            facility_id=user.facility_id,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication is not configured",
        ) from exc

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserResponse.model_validate(user.model_dump(by_alias=True)),
    )


@router.get("/me", response_model=UserResponse)
async def read_current_user(
    current_user: UserDocument = Depends(get_current_user),
) -> UserResponse:
    """Return the authenticated user's profile."""
    return UserResponse.model_validate(current_user.model_dump(by_alias=True))
