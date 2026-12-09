from datetime import timedelta
from typing import Any

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

from app.api.deps import (
    assert_transfer_access,
    facility_scope_filter,
    get_current_user,
    require_admin,
    require_district_officer,
    require_facility_access,
    require_pharmacist,
    transfer_scope_filter,
)
from app.core.config import settings
from app.core.database import get_db
from app.core.indexes import Collections
from app.core.security import create_access_token, decode_access_token, hash_password
from app.main import app
from app.models import TransferDocument, TransferStatus, UserDocument, UserRole


class FakeUsersCollection:
    """In-memory async stub for the MongoDB `users` collection."""

    def __init__(self, users: list[dict[str, Any]]) -> None:
        self._users = users

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for user in self._users:
            if all(user.get(k) == v for k, v in query.items()):
                return dict(user)
        return None


class FakeDB:
    """In-memory async stub for AsyncDatabase."""

    def __init__(self, users: list[dict[str, Any]]) -> None:
        self._collections = {Collections.USERS: FakeUsersCollection(users)}

    def __getitem__(self, name: str) -> Any:
        return self._collections[name]


@pytest.fixture
def auth_client(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET", "test-secret-key-for-mediflow-ai-jwt-signing")
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    monkeypatch.setattr(settings, "JWT_EXPIRE_MINUTES", 60)

    pw_hash = hash_password("CorrectPass123!")
    users_data = [
        {
            "_id": "user-admin-1",
            "name": "Admin User",
            "email": "admin@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.ADMIN.value,
            "facility_id": None,
        },
        {
            "_id": "user-officer-1",
            "name": "District Officer",
            "email": "officer@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.DISTRICT_OFFICER.value,
            "facility_id": None,
        },
        {
            "_id": "user-pharm-a",
            "name": "Pharmacist A",
            "email": "pharma@mediflow.ai",
            "password_hash": pw_hash,
            "role": UserRole.PHARMACIST.value,
            "facility_id": "fac-a",
        },
    ]
    fake_db = FakeDB(users_data)

    # Mount a temporary test-only router to exercise role and scope dependencies via FastAPI
    test_router = APIRouter(prefix="/_test_rbac")

    @test_router.get("/admin-only")
    async def admin_only(user: UserDocument = Depends(require_admin)):
        return {"ok": True, "user_id": user.id}

    @test_router.get("/officer-only")
    async def officer_only(user: UserDocument = Depends(require_district_officer)):
        return {"ok": True, "user_id": user.id}

    @test_router.get("/pharmacist-only")
    async def pharmacist_only(user: UserDocument = Depends(require_pharmacist)):
        return {"ok": True, "user_id": user.id}

    @test_router.get("/facilities/{facility_id}")
    async def read_facility(user: UserDocument = Depends(require_facility_access)):
        return {"ok": True, "user_id": user.id}

    @test_router.get("/transfers/{from_id}/{to_id}")
    async def read_transfer(
        from_id: str,
        to_id: str,
        user: UserDocument = Depends(get_current_user),
    ):
        transfer = TransferDocument(
            from_id=from_id,
            to_id=to_id,
            medicine_id="med-x",
            quantity=10,
            status=TransferStatus.PROPOSED,
            reason="Test transfer access",
        )
        assert_transfer_access(user, transfer)
        return {"ok": True, "user_id": user.id}

    app.include_router(test_router)
    app.dependency_overrides[get_db] = lambda: fake_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        app.routes[:] = [r for r in app.routes if not getattr(r, "path", "").startswith("/_test_rbac")]


def _login(client: TestClient, email: str, password: str = "CorrectPass123!") -> dict[str, Any]:
    resp = client.post("/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()


def test_successful_login_all_roles_and_me(auth_client: TestClient) -> None:
    for email, expected_role, expected_fac in [
        ("ADMIN@mediflow.ai", "admin", None),
        ("officer@mediflow.ai", "district_officer", None),
        ("pharma@mediflow.ai", "pharmacist", "fac-a"),
    ]:
        data = _login(auth_client, email)
        assert data["token_type"] == "bearer"
        assert data["expires_in"] == 3600
        assert data["user"]["role"] == expected_role
        assert data["user"]["facility_id"] == expected_fac
        assert "password_hash" not in data["user"]

        decoded = decode_access_token(data["access_token"])
        assert decoded.role == expected_role
        assert decoded.facility_id == expected_fac

        me_resp = auth_client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {data['access_token']}"},
        )
        assert me_resp.status_code == 200
        assert me_resp.json()["email"] == email.lower()


def test_login_wrong_password_and_unknown_email(auth_client: TestClient) -> None:
    wrong_pw = auth_client.post(
        "/auth/login",
        json={"email": "officer@mediflow.ai", "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401
    assert wrong_pw.json()["detail"] == "Invalid email or password"

    unknown = auth_client.post(
        "/auth/login",
        json={"email": "missing@mediflow.ai", "password": "CorrectPass123!"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == "Invalid email or password"


def test_expired_invalid_and_missing_tokens(auth_client: TestClient) -> None:
    expired_token, _ = create_access_token(
        subject="user-officer-1",
        role=UserRole.DISTRICT_OFFICER.value,
        expires_delta=timedelta(seconds=-5),
    )
    expired_resp = auth_client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert expired_resp.status_code == 401
    assert "expired" in expired_resp.json()["detail"].lower()

    invalid_resp = auth_client.get(
        "/auth/me",
        headers={"Authorization": "Bearer not.a.valid.jwt"},
    )
    assert invalid_resp.status_code == 401

    missing_resp = auth_client.get("/auth/me")
    assert missing_resp.status_code == 401


def test_role_based_forbidden_access(auth_client: TestClient) -> None:
    admin_tok = _login(auth_client, "admin@mediflow.ai")["access_token"]
    officer_tok = _login(auth_client, "officer@mediflow.ai")["access_token"]
    pharm_tok = _login(auth_client, "pharma@mediflow.ai")["access_token"]

    # Admin-only route
    assert auth_client.get("/_test_rbac/admin-only", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/admin-only", headers={"Authorization": f"Bearer {officer_tok}"}).status_code == 403
    assert auth_client.get("/_test_rbac/admin-only", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 403

    # District officer-only route
    assert auth_client.get("/_test_rbac/officer-only", headers={"Authorization": f"Bearer {officer_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/officer-only", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 403
    assert auth_client.get("/_test_rbac/officer-only", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 403

    # Pharmacist-only route
    assert auth_client.get("/_test_rbac/pharmacist-only", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/pharmacist-only", headers={"Authorization": f"Bearer {officer_tok}"}).status_code == 403
    assert auth_client.get("/_test_rbac/pharmacist-only", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 403


def test_pharmacist_facility_and_linked_transfer_scoping(auth_client: TestClient) -> None:
    admin_tok = _login(auth_client, "admin@mediflow.ai")["access_token"]
    officer_tok = _login(auth_client, "officer@mediflow.ai")["access_token"]
    pharm_tok = _login(auth_client, "pharma@mediflow.ai")["access_token"]

    # Pharmacist can access own facility (fac-a) but is forbidden from fac-b
    assert auth_client.get("/_test_rbac/facilities/fac-a", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/facilities/fac-b", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 403

    # Officer and Admin can access any facility
    assert auth_client.get("/_test_rbac/facilities/fac-b", headers={"Authorization": f"Bearer {officer_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/facilities/fac-b", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 200

    # Pharmacist can access transfers where fac-a is donor or receiver, forbidden otherwise
    assert auth_client.get("/_test_rbac/transfers/fac-a/fac-b", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/transfers/fac-c/fac-a", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/transfers/fac-b/fac-c", headers={"Authorization": f"Bearer {pharm_tok}"}).status_code == 403

    # Officer and Admin can access unlinked transfers
    assert auth_client.get("/_test_rbac/transfers/fac-b/fac-c", headers={"Authorization": f"Bearer {officer_tok}"}).status_code == 200
    assert auth_client.get("/_test_rbac/transfers/fac-b/fac-c", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 200


def test_scope_query_filters() -> None:
    pharmacist = UserDocument(
        _id="u1",
        name="P",
        email="p@mediflow.ai",
        password_hash="x",
        role=UserRole.PHARMACIST,
        facility_id="fac-a",
    )
    officer = UserDocument(
        _id="u2",
        name="O",
        email="o@mediflow.ai",
        password_hash="x",
        role=UserRole.DISTRICT_OFFICER,
        facility_id=None,
    )

    assert facility_scope_filter(pharmacist) == {"facility_id": "fac-a"}
    assert facility_scope_filter(officer) == {}
    assert facility_scope_filter(officer, "fac-b") == {"facility_id": "fac-b"}

    assert transfer_scope_filter(pharmacist) == {"$or": [{"from_id": "fac-a"}, {"to_id": "fac-a"}]}
    assert transfer_scope_filter(officer) == {}
