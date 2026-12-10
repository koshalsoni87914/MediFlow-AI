from __future__ import annotations

import argparse
import asyncio
import math
import random
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

# Ensure `backend/` is on sys.path whether invoked from repo root or `backend/`
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.core.database import db_manager
from app.core.indexes import Tables, generate_id
from app.core.security import hash_password, password_hasher
from app.models import (
    BatchDocument,
    ConsumptionDocument,
    FacilityDocument,
    IncomingOrderDocument,
    IncomingOrderStatus,
    MedicineDocument,
    SettingsDocument,
    UserDocument,
    UserRole,
)

FIXED_SEED = 42
DEMO_PASSWORD = "DemoPass123!"
DEMO_MONTHS_DAYS = 548  # ~18 months of daily records
ACCEPTANCE_HISTORY_DAYS = 60  # multiple of 4 and >= 28-day moving average window


def _make_id(prefix_hex: str, index: int) -> str:
    """Create a deterministic 24-char hex identifier compatible with ObjectId strings."""
    return f"{prefix_hex}{index:016x}"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate straight-line great-circle distance in km."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


@dataclass
class SeedDataset:
    scenario: str
    reference_today: date
    settings: SettingsDocument
    users: list[UserDocument]
    facilities: list[FacilityDocument]
    medicines: list[MedicineDocument]
    batches: list[BatchDocument]
    consumption: list[ConsumptionDocument]
    incoming_orders: list[IncomingOrderDocument]
    demo_logins: list[dict[str, str]]


DEMO_FACILITIES_SPEC = [
    ("Central District Medical Store", "warehouse", 28.6139, 77.2090, True, 2.2),
    ("Metro General Hospital", "hospital", 28.6690, 77.2280, True, 1.8),
    ("Northside Community Hospital", "hospital", 28.7320, 77.1450, True, 1.5),
    ("East Valley Health Center", "health_center", 28.6250, 77.3850, True, 1.1),
    ("Westgate Clinic", "clinic", 28.5980, 77.0420, False, 0.7),
    ("Southridge Rural Clinic", "clinic", 28.4350, 77.2450, False, 0.6),
    ("Riverside Primary Care", "health_center", 28.5560, 77.3100, True, 1.0),
    ("Highland District Clinic", "clinic", 28.7850, 77.3200, False, 0.65),
]

DEMO_MEDICINES_SPEC = [
    ("Amoxicillin 500mg", "capsule", "capsules", 100, False, 7, 14.0),
    ("Paracetamol 500mg", "tablet", "tablets", 100, False, 5, 22.0),
    ("Metformin 500mg", "tablet", "tablets", 100, False, 8, 16.0),
    ("Azithromycin 250mg", "tablet", "tablets", 30, False, 7, 9.0),
    ("Ibuprofen 400mg", "tablet", "tablets", 100, False, 6, 15.0),
    ("Ciprofloxacin 500mg", "tablet", "tablets", 50, False, 8, 8.0),
    ("Oral Rehydration Salts", "sachet", "sachets", 50, False, 5, 18.0),
    ("Omeprazole 20mg", "capsule", "capsules", 100, False, 7, 12.0),
    ("Atorvastatin 20mg", "tablet", "tablets", 90, False, 9, 10.0),
    ("Amlodipine 5mg", "tablet", "tablets", 100, False, 8, 13.0),
    ("Losartan 50mg", "tablet", "tablets", 100, False, 8, 11.0),
    ("Insulin Regular 100IU/mL", "vial", "vials", 10, True, 12, 4.5),
    ("Insulin Glargine 100IU/mL", "vial", "vials", 10, True, 14, 3.5),
    ("Oxytocin 10IU/mL", "ampoule", "ampoules", 25, True, 10, 4.0),
    ("Ceftriaxone 1g", "vial", "vials", 20, True, 9, 6.0),
    ("Epinephrine 1mg/mL", "ampoule", "ampoules", 20, True, 10, 3.0),
    ("Tetanus Toxoid Vaccine", "vial", "vials", 20, True, 14, 3.5),
    ("Salbutamol Inhaler 100mcg", "inhaler", "inhalers", 10, False, 9, 5.0),
    ("Prednisolone 5mg", "tablet", "tablets", 100, False, 7, 8.5),
    ("Doxycycline 100mg", "capsule", "capsules", 100, False, 7, 7.5),
    ("Furosemide 40mg", "tablet", "tablets", 100, False, 6, 9.0),
    ("Hydrochlorothiazide 25mg", "tablet", "tablets", 100, False, 7, 8.0),
    ("Albendazole 400mg", "tablet", "tablets", 50, False, 6, 6.5),
    ("Ferrous Sulfate + Folic Acid", "tablet", "tablets", 100, False, 5, 14.0),
    ("Zinc Sulfate 20mg", "tablet", "tablets", 100, False, 6, 10.0),
    ("Gentamicin 80mg/2mL", "ampoule", "ampoules", 25, False, 9, 4.5),
    ("Diazepam 5mg/mL", "ampoule", "ampoules", 20, False, 11, 2.5),
    ("Heparin Sodium 5000IU/mL", "vial", "vials", 10, True, 12, 3.0),
    ("Normal Saline 0.9% 500mL", "bag", "bags", 20, False, 5, 16.0),
    ("Ringer Lactate 500mL", "bag", "bags", 20, False, 5, 12.0),
]


def _build_demo_users(default_facility_id: str, hashed_pw: str) -> tuple[list[UserDocument], list[dict[str, str]]]:
    specs = [
        ("Asha Rao", "officer@mediflow.ai", UserRole.DISTRICT_OFFICER, None, "All facilities"),
        ("Vikram Mehta", "pharmacist@mediflow.ai", UserRole.PHARMACIST, default_facility_id, default_facility_id),
        ("Neha Kapoor", "admin@mediflow.ai", UserRole.ADMIN, None, "Full system"),
    ]
    users: list[UserDocument] = []
    logins: list[dict[str, str]] = []
    for idx, (name, email, role, fac_id, scope) in enumerate(specs, start=1):
        users.append(
            UserDocument(
                _id=_make_id("67500001", idx),
                name=name,
                email=email,
                password_hash=hashed_pw,
                role=role,
                facility_id=fac_id,
            )
        )
        logins.append(
            {
                "role": role.value,
                "email": email,
                "password": DEMO_PASSWORD,
                "scope": scope,
            }
        )
    return users, logins


def build_demo_dataset(reference_today: date | None = None, seed: int = FIXED_SEED) -> SeedDataset:
    """Build deterministic demo dataset (8 facilities, 30 medicines, 18 months consumption)."""
    today = reference_today or date.today()
    rng = random.Random(seed)
    hashed_pw = hash_password(DEMO_PASSWORD)

    facilities: list[FacilityDocument] = []
    fac_scales: dict[str, float] = {}
    for idx, (name, ftype, lat, lon, cold, scale) in enumerate(DEMO_FACILITIES_SPEC, start=1):
        fid = _make_id("67500002", idx)
        facilities.append(
            FacilityDocument(
                _id=fid,
                name=name,
                type=ftype,
                latitude=lat,
                longitude=lon,
                has_cold_storage=cold,
            )
        )
        fac_scales[fid] = scale

    medicines: list[MedicineDocument] = []
    med_base_demand: dict[str, float] = {}
    for idx, (name, form, unit, pack_size, cold_chain, lead_time, base_demand) in enumerate(
        DEMO_MEDICINES_SPEC, start=1
    ):
        mid = _make_id("67500003", idx)
        medicines.append(
            MedicineDocument(
                _id=mid,
                name=name,
                form=form,
                unit=unit,
                pack_size=pack_size,
                cold_chain=cold_chain,
                lead_time_days=lead_time,
            )
        )
        med_base_demand[mid] = base_demand

    users, demo_logins = _build_demo_users(facilities[1].id or "", hashed_pw)
    demo_logins[1]["scope"] = facilities[1].name

    start_date = today - timedelta(days=DEMO_MONTHS_DAYS)
    weekday_factors = [1.18, 1.12, 1.05, 1.02, 1.08, 0.80, 0.55]

    consumption: list[ConsumptionDocument] = []
    avg_daily_map: dict[tuple[str, str], float] = {}

    for f_idx, fac in enumerate(facilities):
        fid = fac.id or ""
        for m_idx, med in enumerate(medicines):
            mid = med.id or ""
            # Clinics without cold storage have minimal/zero cold-chain usage
            if med.cold_chain and not fac.has_cold_storage:
                avg_daily_map[(fid, mid)] = 0.0
                for offset in range(DEMO_MONTHS_DAYS):
                    d = start_date + timedelta(days=offset)
                    consumption.append(
                        ConsumptionDocument(
                            facility_id=fid,
                            medicine_id=mid,
                            date=d,
                            quantity=0.0,
                            stocked_out=False,
                        )
                    )
                continue

            base = med_base_demand[mid] * fac_scales[fid]
            phase_shift = (m_idx * 0.45) + (f_idx * 0.2)
            recent_sum = 0.0
            recent_non_oos = 0

            for offset in range(DEMO_MONTHS_DAYS):
                d = start_date + timedelta(days=offset)
                weekday_mult = weekday_factors[d.weekday()]
                season_mult = 1.0 + 0.20 * math.sin((2 * math.pi * offset / 365.0) + phase_shift)
                noise = rng.gauss(1.0, 0.12)
                spike = rng.uniform(1.8, 2.7) if rng.random() < 0.02 else 1.0

                # Simulate ~1.5% historical stockout days (excluding last 35 days so recent demand is clean)
                is_oos = offset < (DEMO_MONTHS_DAYS - 35) and rng.random() < 0.015
                if is_oos:
                    qty = 0.0
                else:
                    qty = round(max(0.0, base * weekday_mult * season_mult * noise * spike), 2)

                if offset >= DEMO_MONTHS_DAYS - 28 and not is_oos:
                    recent_sum += qty
                    recent_non_oos += 1

                consumption.append(
                    ConsumptionDocument(
                        facility_id=fid,
                        medicine_id=mid,
                        date=d,
                        quantity=qty,
                        stocked_out=is_oos,
                    )
                )

            avg_daily_map[(fid, mid)] = (recent_sum / recent_non_oos) if recent_non_oos else base

    # Planted shortage and expiry scenarios:
    # Shortage pairs: (facility_idx, medicine_idx, days_of_cover)
    planted_shortages = {
        (4, 0): 2.5,   # Westgate Clinic - Amoxicillin 500mg (Critical)
        (4, 1): 3.5,   # Westgate Clinic - Paracetamol 500mg (Critical)
        (5, 2): 3.0,   # Southridge Rural Clinic - Metformin 500mg (Critical)
        (1, 11): 4.0,  # Metro General Hospital - Insulin Regular (Critical cold-chain)
        (6, 6): 6.0,   # Riverside Primary Care - ORS (Critical/High)
        (7, 4): 8.0,   # Highland District Clinic - Ibuprofen (High)
    }

    # Expiry-risk / donor surplus pairs: (facility_idx, medicine_idx, batch1_days, batch1_expiry_days, batch2_days, batch2_expiry_days)
    planted_expiry_surplus = {
        (0, 0): (55.0, 25, 45.0, 260),   # Central Store - Amoxicillin expiring soon + healthy batch
        (2, 1): (50.0, 24, 40.0, 240),   # Northside Hospital - Paracetamol expiring soon
        (0, 2): (48.0, 28, 35.0, 250),   # Central Store - Metformin expiring soon
        (2, 11): (45.0, 26, 30.0, 210),  # Northside Hospital - Insulin Regular (cold storage!)
        (3, 6): (50.0, 27, 30.0, 220),   # East Valley Health Center - ORS expiring soon
    }

    batches: list[BatchDocument] = []
    for f_idx, fac in enumerate(facilities):
        fid = fac.id or ""
        for m_idx, med in enumerate(medicines):
            mid = med.id or ""
            if med.cold_chain and not fac.has_cold_storage:
                continue

            avg_d = max(1.0, avg_daily_map[(fid, mid)])

            if (f_idx, m_idx) in planted_shortages:
                cover_days = planted_shortages[(f_idx, m_idx)]
                qty = max(1, int(round(avg_d * cover_days)))
                batches.append(
                    BatchDocument(
                        facility_id=fid,
                        medicine_id=mid,
                        batch_no=f"DM-{f_idx + 1:02d}{m_idx + 1:02d}-S1",
                        quantity=qty,
                        reserved=0,
                        expiry_date=today + timedelta(days=rng.randint(120, 260)),
                    )
                )
            elif (f_idx, m_idx) in planted_expiry_surplus:
                d1, exp1, d2, exp2 = planted_expiry_surplus[(f_idx, m_idx)]
                q1 = max(10, int(round(avg_d * d1)))
                q2 = max(10, int(round(avg_d * d2)))
                batches.append(
                    BatchDocument(
                        facility_id=fid,
                        medicine_id=mid,
                        batch_no=f"DM-{f_idx + 1:02d}{m_idx + 1:02d}-E1",
                        quantity=q1,
                        reserved=0,
                        expiry_date=today + timedelta(days=exp1),
                    )
                )
                batches.append(
                    BatchDocument(
                        facility_id=fid,
                        medicine_id=mid,
                        batch_no=f"DM-{f_idx + 1:02d}{m_idx + 1:02d}-E2",
                        quantity=q2,
                        reserved=0,
                        expiry_date=today + timedelta(days=exp2),
                    )
                )
            else:
                # Normal healthy 35-65 days of cover split across 1 or 2 batches
                total_days = rng.uniform(35.0, 65.0)
                total_qty = max(5, int(round(avg_d * total_days)))
                if rng.random() < 0.45 and total_qty >= 10:
                    q1 = int(total_qty * 0.4)
                    q2 = total_qty - q1
                    batches.append(
                        BatchDocument(
                            facility_id=fid,
                            medicine_id=mid,
                            batch_no=f"DM-{f_idx + 1:02d}{m_idx + 1:02d}-A",
                            quantity=q1,
                            reserved=0,
                            expiry_date=today + timedelta(days=rng.randint(75, 160)),
                        )
                    )
                    batches.append(
                        BatchDocument(
                            facility_id=fid,
                            medicine_id=mid,
                            batch_no=f"DM-{f_idx + 1:02d}{m_idx + 1:02d}-B",
                            quantity=q2,
                            reserved=0,
                            expiry_date=today + timedelta(days=rng.randint(200, 365)),
                        )
                    )
                else:
                    batches.append(
                        BatchDocument(
                            facility_id=fid,
                            medicine_id=mid,
                            batch_no=f"DM-{f_idx + 1:02d}{m_idx + 1:02d}-A",
                            quantity=total_qty,
                            reserved=0,
                            expiry_date=today + timedelta(days=rng.randint(120, 340)),
                        )
                    )

    # Planted incoming orders (avoiding the critical shortage pairs so transfers/procurement trigger)
    incoming_orders: list[IncomingOrderDocument] = []
    order_candidates = [
        (0, 3, 180, 4, IncomingOrderStatus.IN_TRANSIT),
        (1, 5, 250, 6, IncomingOrderStatus.IN_TRANSIT),
        (2, 7, 300, 8, IncomingOrderStatus.PENDING),
        (3, 8, 200, 5, IncomingOrderStatus.IN_TRANSIT),
        (4, 9, 150, 10, IncomingOrderStatus.PENDING),
        (5, 10, 120, 7, IncomingOrderStatus.PENDING),
        (6, 18, 200, 6, IncomingOrderStatus.IN_TRANSIT),
        (7, 19, 150, 9, IncomingOrderStatus.PENDING),
        (0, 14, 100, 5, IncomingOrderStatus.IN_TRANSIT),
        (1, 28, 160, 4, IncomingOrderStatus.IN_TRANSIT),
        (2, 29, 140, 11, IncomingOrderStatus.PENDING),
        (3, 23, 300, 7, IncomingOrderStatus.PENDING),
    ]
    for f_idx, m_idx, qty, eta_days, status in order_candidates:
        incoming_orders.append(
            IncomingOrderDocument(
                facility_id=facilities[f_idx].id or "",
                medicine_id=medicines[m_idx].id or "",
                quantity=qty,
                expected_date=today + timedelta(days=eta_days),
                status=status,
            )
        )

    return SeedDataset(
        scenario="demo",
        reference_today=today,
        settings=SettingsDocument(),
        users=users,
        facilities=facilities,
        medicines=medicines,
        batches=batches,
        consumption=consumption,
        incoming_orders=incoming_orders,
        demo_logins=demo_logins,
    )


def build_acceptance_dataset(reference_today: date | None = None) -> SeedDataset:
    """Build exact PRD Page 7 acceptance test dataset (Facilities A, B, C and Medicine X)."""
    today = reference_today or date.today()
    hashed_pw = hash_password(DEMO_PASSWORD)

    # Coordinates anchored at A=(28.6139, 77.2090):
    # B is ~12.0 km north (+0.1079 deg lat)
    # C is ~40.0 km east (+0.4092 deg lon at lat 28.6139)
    fac_a_id = _make_id("67510002", 1)
    fac_b_id = _make_id("67510002", 2)
    fac_c_id = _make_id("67510002", 3)

    facilities = [
        FacilityDocument(
            _id=fac_a_id,
            name="Facility A",
            type="clinic",
            latitude=28.6139,
            longitude=77.2090,
            has_cold_storage=False,
        ),
        FacilityDocument(
            _id=fac_b_id,
            name="Facility B",
            type="hospital",
            latitude=28.7218,
            longitude=77.2090,
            has_cold_storage=False,
        ),
        FacilityDocument(
            _id=fac_c_id,
            name="Facility C",
            type="hospital",
            latitude=28.6139,
            longitude=77.6182,
            has_cold_storage=False,
        ),
    ]

    med_x_id = _make_id("67510003", 1)
    medicines = [
        MedicineDocument(
            _id=med_x_id,
            name="Medicine X",
            form="tablet",
            unit="tablets",
            pack_size=10,
            cold_chain=False,
            lead_time_days=10,
        )
    ]

    users, demo_logins = _build_demo_users(fac_a_id, hashed_pw)
    demo_logins[1]["scope"] = "Facility A"

    start_date = today - timedelta(days=ACCEPTANCE_HISTORY_DAYS)
    a_pattern = [1.0, 1.0, 1.0, 2.0]  # repeating daily use, average 1.25

    consumption: list[ConsumptionDocument] = []
    for offset in range(ACCEPTANCE_HISTORY_DAYS):
        d = start_date + timedelta(days=offset)
        consumption.append(
            ConsumptionDocument(
                facility_id=fac_a_id,
                medicine_id=med_x_id,
                date=d,
                quantity=a_pattern[offset % 4],
                stocked_out=False,
            )
        )
        consumption.append(
            ConsumptionDocument(
                facility_id=fac_b_id,
                medicine_id=med_x_id,
                date=d,
                quantity=1.0,
                stocked_out=False,
            )
        )
        consumption.append(
            ConsumptionDocument(
                facility_id=fac_c_id,
                medicine_id=med_x_id,
                date=d,
                quantity=1.0,
                stocked_out=False,
            )
        )

    batches = [
        BatchDocument(
            facility_id=fac_a_id,
            medicine_id=med_x_id,
            batch_no="ACC-A-01",
            quantity=5,
            reserved=0,
            expiry_date=today + timedelta(days=120),
        ),
        BatchDocument(
            facility_id=fac_b_id,
            medicine_id=med_x_id,
            batch_no="ACC-B-01",
            quantity=60,
            reserved=0,
            expiry_date=today + timedelta(days=30),
        ),
        BatchDocument(
            facility_id=fac_b_id,
            medicine_id=med_x_id,
            batch_no="ACC-B-02",
            quantity=40,
            reserved=0,
            expiry_date=today + timedelta(days=300),
        ),
        BatchDocument(
            facility_id=fac_c_id,
            medicine_id=med_x_id,
            batch_no="ACC-C-01",
            quantity=20,
            reserved=0,
            expiry_date=today + timedelta(days=200),
        ),
    ]

    return SeedDataset(
        scenario="acceptance",
        reference_today=today,
        settings=SettingsDocument(),
        users=users,
        facilities=facilities,
        medicines=medicines,
        batches=batches,
        consumption=consumption,
        incoming_orders=[],
        demo_logins=demo_logins,
    )


async def _insert_in_chunks(
    session: Any,
    sql: str,
    rows: list[tuple[Any, ...]],
    chunk_size: int = 2000,
) -> None:
    for start in range(0, len(rows), chunk_size):
        await session.execute_many(sql, rows[start : start + chunk_size])


async def seed_database(dataset: SeedDataset) -> dict[str, int]:
    """Reset all PostgreSQL/Supabase tables cleanly and insert the generated seed dataset."""
    if not settings.DATABASE_URL.strip():
        raise RuntimeError("DATABASE_URL is not configured in backend/.env.")

    await db_manager.connect()
    try:
        if db_manager.last_error:
            raise RuntimeError(f"Could not connect to database: {db_manager.last_error}")

        session = db_manager.create_session()
        try:
            async with session.transaction():
                all_tables = [
                    Tables.PROCUREMENT,
                    Tables.TRANSFERS,
                    Tables.RISKS,
                    Tables.FORECASTS,
                    Tables.INCOMING_ORDERS,
                    Tables.CONSUMPTION,
                    Tables.BATCHES,
                    Tables.MEDICINES,
                    Tables.FACILITIES,
                    Tables.USERS,
                    Tables.SETTINGS,
                ]
                for tbl in all_tables:
                    await session.execute(f"DELETE FROM {tbl}")

                cfg = dataset.settings
                await session.execute(
                    f"""
                    INSERT INTO {Tables.SETTINGS} (
                        id, safety_days, max_distance_km, min_shelf_life_days,
                        review_days, donor_surplus_horizon_days, critical_days, watch_buffer_days
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        cfg.id or generate_id(),
                        cfg.safety_days,
                        cfg.max_distance_km,
                        cfg.min_shelf_life_days,
                        cfg.review_days,
                        cfg.donor_surplus_horizon_days,
                        cfg.critical_days,
                        cfg.watch_buffer_days,
                    ),
                )

                await _insert_in_chunks(
                    session,
                    f"""
                    INSERT INTO {Tables.USERS} (id, name, email, password_hash, role, facility_id)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (u.id or generate_id(), u.name, u.email, u.password_hash, u.role, u.facility_id)
                        for u in dataset.users
                    ],
                )
                await _insert_in_chunks(
                    session,
                    f"""
                    INSERT INTO {Tables.FACILITIES} (id, name, type, latitude, longitude, has_cold_storage)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            f.id or generate_id(),
                            f.name,
                            f.type,
                            f.latitude,
                            f.longitude,
                            f.has_cold_storage,
                        )
                        for f in dataset.facilities
                    ],
                )
                await _insert_in_chunks(
                    session,
                    f"""
                    INSERT INTO {Tables.MEDICINES}
                        (id, name, form, unit, pack_size, cold_chain, lead_time_days)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            m.id or generate_id(),
                            m.name,
                            m.form,
                            m.unit,
                            m.pack_size,
                            m.cold_chain,
                            m.lead_time_days,
                        )
                        for m in dataset.medicines
                    ],
                )
                await _insert_in_chunks(
                    session,
                    f"""
                    INSERT INTO {Tables.BATCHES}
                        (id, facility_id, medicine_id, batch_no, quantity, reserved, expiry_date)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            b.id or generate_id(),
                            b.facility_id,
                            b.medicine_id,
                            b.batch_no,
                            b.quantity,
                            b.reserved,
                            b.expiry_date,
                        )
                        for b in dataset.batches
                    ],
                )
                await _insert_in_chunks(
                    session,
                    f"""
                    INSERT INTO {Tables.CONSUMPTION}
                        (id, facility_id, medicine_id, date, quantity, stocked_out)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    [
                        (
                            c.id or generate_id(),
                            c.facility_id,
                            c.medicine_id,
                            c.date,
                            c.quantity,
                            c.stocked_out,
                        )
                        for c in dataset.consumption
                    ],
                )
                if dataset.incoming_orders:
                    await _insert_in_chunks(
                        session,
                        f"""
                        INSERT INTO {Tables.INCOMING_ORDERS}
                            (id, facility_id, medicine_id, quantity, expected_date, status)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (
                                o.id or generate_id(),
                                o.facility_id,
                                o.medicine_id,
                                o.quantity,
                                o.expected_date,
                                o.status,
                            )
                            for o in dataset.incoming_orders
                        ],
                    )
        finally:
            await session.close()

        return {
            Tables.SETTINGS: 1,
            Tables.USERS: len(dataset.users),
            Tables.FACILITIES: len(dataset.facilities),
            Tables.MEDICINES: len(dataset.medicines),
            Tables.BATCHES: len(dataset.batches),
            Tables.CONSUMPTION: len(dataset.consumption),
            Tables.INCOMING_ORDERS: len(dataset.incoming_orders),
        }
    finally:
        await db_manager.close()


def _print_summary(dataset: SeedDataset, counts: dict[str, int]) -> None:
    print(f"\n=== MediFlow AI Seed Complete ({dataset.scenario} scenario) ===")
    print(f"Database         : {db_manager.db_name}")
    print(f"App 'today' date : {dataset.reference_today.isoformat()} (day after last consumption)")
    print("Inserted counts  :")
    for key, val in counts.items():
        print(f"  - {key:<16}: {val}")

    if dataset.scenario == "acceptance":
        fac_a, fac_b, fac_c = dataset.facilities
        dist_ab = haversine_km(fac_a.latitude, fac_a.longitude, fac_b.latitude, fac_b.longitude)
        dist_ac = haversine_km(fac_a.latitude, fac_a.longitude, fac_c.latitude, fac_c.longitude)
        print(f"Distances        : A-B = {dist_ab:.2f} km, A-C = {dist_ac:.2f} km")

    print("\nDemo Logins:")
    print(f"  {'Role':<18} {'Email':<26} {'Password':<16} {'Scope'}")
    print(f"  {'-' * 18} {'-' * 26} {'-' * 16} {'-' * 24}")
    for login in dataset.demo_logins:
        print(
            f"  {login['role']:<18} {login['email']:<26} {login['password']:<16} {login['scope']}"
        )
    print()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reset and seed MediFlow AI Supabase PostgreSQL database."
    )
    parser.add_argument(
        "--scenario",
        choices=["demo", "acceptance"],
        required=True,
        help="Seed scenario to load: 'demo' or 'acceptance'.",
    )
    parser.add_argument(
        "--confirm-reset",
        action="store_true",
        help="Required flag confirming all existing database tables will be cleared.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.confirm_reset:
        print(
            "Refusing to run: seeding resets all tables in the database. "
            "Pass --confirm-reset to proceed.",
            file=sys.stderr,
        )
        return 1

    dataset = (
        build_demo_dataset()
        if args.scenario == "demo"
        else build_acceptance_dataset()
    )

    try:
        counts = asyncio.run(seed_database(dataset))
    except Exception as exc:
        print(f"Seed failed: {exc}", file=sys.stderr)
        return 1

    _print_summary(dataset, counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
