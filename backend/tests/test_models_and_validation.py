from datetime import date, datetime, timezone

import pytest
from bson import ObjectId
from pydantic import ValidationError

from app.models import (
    BatchDocument,
    ConsumptionDocument,
    FacilityDocument,
    ForecastDocument,
    IncomingOrderDocument,
    MedicineDocument,
    ProcurementDocument,
    RiskDocument,
    RiskLevel,
    SettingsDocument,
    TransferBatchLine,
    TransferDocument,
    TransferHistoryEntry,
    TransferStatus,
    UserDocument,
    UserRole,
)
from app.schemas import (
    BatchCreate,
    BatchUpdate,
    ConsumptionCreate,
    FacilityCreate,
    ForecastCreate,
    IncomingOrderCreate,
    MedicineCreate,
    ProcurementCreate,
    RiskCreate,
    SettingsUpdate,
    TransferCreate,
    UserCreate,
    UserResponse,
)


def test_all_prd_collection_models_valid_and_mongo_serialization() -> None:
    oid = ObjectId()
    user = UserDocument(
        _id=oid,
        name="Dr. Asha Rao",
        email="  ASHA.Rao@Health.gov ",
        password_hash="hashed_pw",
        role=UserRole.DISTRICT_OFFICER,
        facility_id=None,
    )
    assert user.id == str(oid)
    assert user.email == "asha.rao@health.gov"
    assert user.to_mongo()["_id"] == str(oid)

    user_resp = UserResponse.model_validate(user.model_dump(by_alias=True))
    assert "password_hash" not in user_resp.model_dump()

    facility = FacilityDocument(
        name="District Central Store",
        type="warehouse",
        latitude=28.6139,
        longitude=77.2090,
        has_cold_storage=True,
    )
    assert facility.has_cold_storage is True

    medicine = MedicineDocument(
        name="Amoxicillin 500mg",
        form="capsule",
        unit="capsules",
        pack_size=100,
        cold_chain=False,
        lead_time_days=10,
    )
    assert medicine.pack_size == 100

    batch = BatchDocument(
        facility_id="fac-1",
        medicine_id="med-1",
        batch_no="B-001",
        quantity=60,
        reserved=60,
        expiry_date=date(2027, 6, 30),
    )
    mongo_batch = batch.to_mongo()
    assert isinstance(mongo_batch["expiry_date"], datetime)
    assert mongo_batch["expiry_date"] == datetime(2027, 6, 30, tzinfo=timezone.utc)

    consumption = ConsumptionDocument(
        facility_id="fac-1",
        medicine_id="med-1",
        date=date(2026, 12, 1),
        quantity=1.25,
        stocked_out=False,
    )
    assert consumption.quantity == 1.25

    order = IncomingOrderDocument(
        facility_id="fac-1",
        medicine_id="med-1",
        quantity=200,
        expected_date=date(2026, 12, 15),
    )
    assert order.status == "pending"

    forecast = ForecastDocument(
        facility_id="fac-1",
        medicine_id="med-1",
        run_id="run-001",
        daily_values=[1.2, 1.5, 0.0],
        model="moving_average_28d",
        error=0.12,
    )
    assert len(forecast.daily_values) == 3

    risk = RiskDocument(
        facility_id="fac-1",
        medicine_id="med-1",
        level=RiskLevel.CRITICAL,
        stockout_date=date(2026, 12, 14),
        expiry_units=0,
    )
    assert risk.level == "Critical"

    transfer = TransferDocument(
        from_id="fac-2",
        to_id="fac-1",
        medicine_id="med-1",
        batch_lines=[TransferBatchLine(batch_no="B-001", quantity=17)],
        quantity=17,
        status=TransferStatus.PROPOSED,
        reason="Prevent critical stockout at fac-1",
        history=[TransferHistoryEntry(status=TransferStatus.PROPOSED)],
    )
    assert transfer.quantity == 17

    procurement = ProcurementDocument(
        facility_id="fac-1",
        medicine_id="med-1",
        quantity=500,
        order_by=date(2026, 12, 12),
        run_id="run-001",
    )
    assert procurement.quantity == 500

    settings_doc = SettingsDocument()
    assert settings_doc.safety_days == 7
    assert settings_doc.max_distance_km == 100.0
    assert settings_doc.min_shelf_life_days == 14


def test_batch_quantity_and_reserved_invariants() -> None:
    # Zero quantity and reserved == quantity are allowed
    zero_batch = BatchCreate(
        facility_id="fac-1",
        medicine_id="med-1",
        batch_no="B-ZERO",
        quantity=0,
        reserved=0,
        expiry_date=date(2027, 1, 1),
    )
    assert zero_batch.quantity == 0

    full_reserved = BatchCreate(
        facility_id="fac-1",
        medicine_id="med-1",
        batch_no="B-FULL",
        quantity=25,
        reserved=25,
        expiry_date=date(2027, 1, 1),
    )
    assert full_reserved.reserved == 25

    # Negative quantity rejected
    with pytest.raises(ValidationError):
        BatchDocument(
            facility_id="fac-1",
            medicine_id="med-1",
            batch_no="B-NEG",
            quantity=-1,
            reserved=0,
            expiry_date=date(2027, 1, 1),
        )

    # Negative reserved rejected
    with pytest.raises(ValidationError):
        BatchCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            batch_no="B-NEGRES",
            quantity=10,
            reserved=-1,
            expiry_date=date(2027, 1, 1),
        )

    # Reserved exceeding quantity rejected in document, create, and update schemas
    with pytest.raises(ValidationError, match="reserved cannot exceed quantity"):
        BatchDocument(
            facility_id="fac-1",
            medicine_id="med-1",
            batch_no="B-OVER",
            quantity=10,
            reserved=11,
            expiry_date=date(2027, 1, 1),
        )

    with pytest.raises(ValidationError, match="reserved cannot exceed quantity"):
        BatchCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            batch_no="B-OVER",
            quantity=10,
            reserved=11,
            expiry_date=date(2027, 1, 1),
        )

    with pytest.raises(ValidationError, match="reserved cannot exceed quantity"):
        BatchUpdate(quantity=5, reserved=6)

    with pytest.raises(ValidationError):
        BatchUpdate(quantity=-5)

    with pytest.raises(ValidationError):
        BatchUpdate(reserved=-1)


def test_negative_quantities_rejected_across_all_collections() -> None:
    with pytest.raises(ValidationError):
        ConsumptionCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            date=date(2026, 12, 1),
            quantity=-0.5,
        )

    with pytest.raises(ValidationError):
        IncomingOrderCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            quantity=-1,
            expected_date=date(2026, 12, 10),
        )

    with pytest.raises(ValidationError):
        TransferCreate(
            from_id="fac-1",
            to_id="fac-2",
            medicine_id="med-1",
            quantity=-5,
            reason="Invalid negative transfer",
        )

    with pytest.raises(ValidationError):
        TransferBatchLine(batch_no="B-1", quantity=-2)

    with pytest.raises(ValidationError):
        ProcurementCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            quantity=-10,
            order_by=date(2026, 12, 10),
            run_id="run-1",
        )

    with pytest.raises(ValidationError):
        ForecastCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            run_id="run-1",
            daily_values=[1.0, -0.1],
            model="moving_average_28d",
            error=0.1,
        )

    with pytest.raises(ValidationError):
        ForecastCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            run_id="run-1",
            daily_values=[1.0, 2.0],
            model="moving_average_28d",
            error=-0.01,
        )

    with pytest.raises(ValidationError):
        RiskCreate(
            facility_id="fac-1",
            medicine_id="med-1",
            level=RiskLevel.OK,
            expiry_units=-3,
        )

    with pytest.raises(ValidationError):
        MedicineCreate(
            name="Insulin",
            form="vial",
            unit="vials",
            pack_size=0,
            cold_chain=True,
            lead_time_days=5,
        )

    with pytest.raises(ValidationError):
        MedicineCreate(
            name="Insulin",
            form="vial",
            unit="vials",
            pack_size=10,
            cold_chain=True,
            lead_time_days=-1,
        )

    with pytest.raises(ValidationError):
        SettingsUpdate(safety_days=-1)

    with pytest.raises(ValidationError):
        SettingsUpdate(max_distance_km=0)


def test_domain_specific_constraints() -> None:
    with pytest.raises(ValidationError, match="Invalid email"):
        UserCreate(
            name="Test User",
            email="not-an-email",
            role=UserRole.PHARMACIST,
            password="securepassword123",
        )

    with pytest.raises(ValidationError):
        FacilityCreate(
            name="Bad Coords",
            type="clinic",
            latitude=95.0,
            longitude=0.0,
        )

    with pytest.raises(ValidationError, match="different facilities"):
        TransferCreate(
            from_id="fac-1",
            to_id="fac-1",
            medicine_id="med-1",
            quantity=10,
            reason="Self transfer should fail",
        )

    with pytest.raises(ValidationError, match="batch_lines"):
        TransferCreate(
            from_id="fac-1",
            to_id="fac-2",
            medicine_id="med-1",
            batch_lines=[TransferBatchLine(batch_no="B-1", quantity=5)],
            quantity=10,
            reason="Mismatched batch total",
        )
