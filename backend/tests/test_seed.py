from datetime import date, timedelta
from pathlib import Path

import pytest

from app.core.indexes import Tables
from app.models import UserRole
from scripts import seed as seed_script
from tests.db_test_helper import query_sqlite_all


def test_cli_refuses_without_confirm_reset(monkeypatch, capsys) -> None:
    called = False

    async def fake_seed_database(_):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(seed_script, "seed_database", fake_seed_database)

    exit_code = seed_script.main(["--scenario", "demo"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "--confirm-reset" in captured.err
    assert called is False


def test_demo_dataset_structure_and_determinism() -> None:
    ref_today = date(2026, 12, 10)
    ds1 = seed_script.build_demo_dataset(reference_today=ref_today)
    ds2 = seed_script.build_demo_dataset(reference_today=ref_today)

    assert len(ds1.facilities) == 8
    assert len(ds1.medicines) == 30
    assert len(ds1.users) == 3
    assert {u.role for u in ds1.users} == {
        UserRole.DISTRICT_OFFICER.value,
        UserRole.PHARMACIST.value,
        UserRole.ADMIN.value,
    }
    assert len(ds1.incoming_orders) > 0

    # Password hashes verify against DemoPass123!
    assert seed_script.password_hasher.verify(seed_script.DEMO_PASSWORD, ds1.users[0].password_hash)

    # 18 months of daily consumption per facility x medicine
    expected_consumption_count = 8 * 30 * seed_script.DEMO_MONTHS_DAYS
    assert len(ds1.consumption) == expected_consumption_count
    assert max(c.date for c in ds1.consumption) == ref_today - timedelta(days=1)
    assert min(c.date for c in ds1.consumption) == ref_today - timedelta(days=seed_script.DEMO_MONTHS_DAYS)

    # Includes historical stockout days and spikes/variability
    assert any(c.stocked_out for c in ds1.consumption)
    assert any(b.expiry_date <= ref_today + timedelta(days=30) for b in ds1.batches)

    # Deterministic across runs
    assert [c.quantity for c in ds1.consumption[:500]] == [c.quantity for c in ds2.consumption[:500]]
    assert [(b.batch_no, b.quantity, b.expiry_date) for b in ds1.batches] == [
        (b.batch_no, b.quantity, b.expiry_date) for b in ds2.batches
    ]


def test_acceptance_dataset_matches_prd_table() -> None:
    ref_today = date(2026, 12, 10)
    ds = seed_script.build_acceptance_dataset(reference_today=ref_today)

    assert len(ds.facilities) == 3
    assert [f.name for f in ds.facilities] == ["Facility A", "Facility B", "Facility C"]
    assert len(ds.medicines) == 1
    assert ds.medicines[0].name == "Medicine X"
    assert ds.medicines[0].lead_time_days == 10
    assert ds.incoming_orders == []
    assert len(ds.users) == 3

    fac_a, fac_b, fac_c = ds.facilities
    dist_ab = seed_script.haversine_km(fac_a.latitude, fac_a.longitude, fac_b.latitude, fac_b.longitude)
    dist_ac = seed_script.haversine_km(fac_a.latitude, fac_a.longitude, fac_c.latitude, fac_c.longitude)
    assert 11.8 <= dist_ab <= 12.2
    assert 39.8 <= dist_ac <= 40.2

    # Check exact daily consumption patterns
    a_consumptions = [c for c in ds.consumption if c.facility_id == fac_a.id]
    b_consumptions = [c for c in ds.consumption if c.facility_id == fac_b.id]
    c_consumptions = [c for c in ds.consumption if c.facility_id == fac_c.id]
    assert len(a_consumptions) == seed_script.ACCEPTANCE_HISTORY_DAYS
    assert [c.quantity for c in a_consumptions[:8]] == [1.0, 1.0, 1.0, 2.0, 1.0, 1.0, 1.0, 2.0]
    assert sum(c.quantity for c in a_consumptions) / len(a_consumptions) == 1.25
    assert all(c.quantity == 1.0 for c in b_consumptions)
    assert all(c.quantity == 1.0 for c in c_consumptions)
    assert max(c.date for c in ds.consumption) == ref_today - timedelta(days=1)

    # Check exact batch quantities and expiries
    a_batches = [b for b in ds.batches if b.facility_id == fac_a.id]
    b_batches = sorted(
        [b for b in ds.batches if b.facility_id == fac_b.id],
        key=lambda b: b.expiry_date,
    )
    c_batches = [b for b in ds.batches if b.facility_id == fac_c.id]

    assert [(b.quantity, b.expiry_date) for b in a_batches] == [(5, ref_today + timedelta(days=120))]
    assert [(b.quantity, b.expiry_date) for b in b_batches] == [
        (60, ref_today + timedelta(days=30)),
        (40, ref_today + timedelta(days=300)),
    ]
    assert [(b.quantity, b.expiry_date) for b in c_batches] == [(20, ref_today + timedelta(days=200))]


@pytest.mark.anyio
async def test_seed_database_resets_all_collections(monkeypatch, tmp_path: Path) -> None:
    db_file = tmp_path / "seed_test.db"
    monkeypatch.setattr(seed_script.settings, "DATABASE_URL", f"sqlite:///{db_file}")

    ds = seed_script.build_acceptance_dataset(reference_today=date(2026, 12, 10))
    counts = await seed_script.seed_database(ds)

    assert counts[Tables.FACILITIES] == 3
    assert counts[Tables.MEDICINES] == 1
    assert counts[Tables.BATCHES] == 4
    assert counts[Tables.USERS] == 3

    # Re-seeding resets tables cleanly without duplicating rows
    counts_again = await seed_script.seed_database(ds)
    assert counts_again[Tables.FACILITIES] == 3
    assert len(query_sqlite_all(db_file, f"SELECT * FROM {Tables.FACILITIES}")) == 3
    assert len(query_sqlite_all(db_file, f"SELECT * FROM {Tables.BATCHES}")) == 4
