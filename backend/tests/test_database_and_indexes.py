from pathlib import Path

import pytest

from app.core.database import UniqueConstraintError, _parse_database_url, db_manager
from app.core.indexes import EXPECTED_INDEXES, SCHEMA_STATEMENTS, Tables
from tests.db_test_helper import make_test_db_manager


def test_required_unique_indexes_and_supabase_url_parsing() -> None:
    assert "uq_users_email" in EXPECTED_INDEXES[Tables.USERS]
    assert "uq_batches_facility_medicine_batch_no" in EXPECTED_INDEXES[Tables.BATCHES]
    assert len(SCHEMA_STATEMENTS) >= 11

    pg = _parse_database_url(
        "postgresql://postgres.projref:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    )
    assert pg["kind"] == "postgres"
    assert pg["port"] == 6543
    assert pg["use_ssl"] is True
    assert pg["db_name"] == "postgres"

    local_pg = _parse_database_url("postgres://postgres:pw@localhost:5432/mediflow")
    assert local_pg["kind"] == "postgres"
    assert local_pg["use_ssl"] is False

    rel_sqlite = _parse_database_url("sqlite:///./mediflow.db")
    assert rel_sqlite["kind"] == "sqlite"
    assert rel_sqlite["path"] == "./mediflow.db"


@pytest.mark.anyio
async def test_ensure_schema_creates_tables_and_enforces_unique_constraints(tmp_path: Path) -> None:
    db_file = tmp_path / "schema_test.db"
    mgr = make_test_db_manager(db_file)
    await mgr.connect(f"sqlite:///{db_file}")
    try:
        session = mgr.create_session()
        try:
            tables = await session.fetch_all(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
            table_names = {t["name"] for t in tables}
            for expected in (
                Tables.USERS,
                Tables.FACILITIES,
                Tables.MEDICINES,
                Tables.BATCHES,
                Tables.CONSUMPTION,
                Tables.INCOMING_ORDERS,
                Tables.FORECASTS,
                Tables.RISKS,
                Tables.TRANSFERS,
                Tables.PROCUREMENT,
                Tables.SETTINGS,
            ):
                assert expected in table_names

            await session.execute(
                f"INSERT INTO {Tables.USERS} (id, name, email, password_hash, role, facility_id) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                ("u1", "Admin", "admin@mediflow.ai", "hash", "admin", None),
            )
            with pytest.raises(UniqueConstraintError):
                await session.execute(
                    f"INSERT INTO {Tables.USERS} (id, name, email, password_hash, role, facility_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    ("u2", "Dup", "admin@mediflow.ai", "hash", "admin", None),
                )
        finally:
            await session.close()
    finally:
        await mgr.close()
