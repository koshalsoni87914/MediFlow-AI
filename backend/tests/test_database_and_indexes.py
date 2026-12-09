from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.indexes import COLLECTION_INDEXES, Collections, ensure_indexes


def test_required_unique_indexes_defined() -> None:
    user_indexes = COLLECTION_INDEXES[Collections.USERS]
    user_email_idx = next(
        (idx for idx in user_indexes if idx.document["name"] == "uq_users_email"),
        None,
    )
    assert user_email_idx is not None
    assert user_email_idx.document["unique"] is True
    assert list(user_email_idx.document["key"].items()) == [("email", 1)]

    batch_indexes = COLLECTION_INDEXES[Collections.BATCHES]
    batch_unique_idx = next(
        (idx for idx in batch_indexes if idx.document["name"] == "uq_batches_facility_medicine_batch_no"),
        None,
    )
    assert batch_unique_idx is not None
    assert batch_unique_idx.document["unique"] is True
    assert list(batch_unique_idx.document["key"].items()) == [
        ("facility_id", 1),
        ("medicine_id", 1),
        ("batch_no", 1),
    ]


@pytest.mark.anyio
async def test_ensure_indexes_creates_indexes_for_all_collections() -> None:
    collections_mock: dict[str, MagicMock] = {}

    def get_collection(name: str) -> MagicMock:
        if name not in collections_mock:
            col = MagicMock()
            col.create_indexes = AsyncMock(return_value=[])
            collections_mock[name] = col
        return collections_mock[name]

    db_mock = MagicMock()
    db_mock.__getitem__.side_effect = get_collection

    await ensure_indexes(db_mock)

    assert set(collections_mock.keys()) == set(COLLECTION_INDEXES.keys())
    for name, expected_models in COLLECTION_INDEXES.items():
        collections_mock[name].create_indexes.assert_awaited_once_with(expected_models)
