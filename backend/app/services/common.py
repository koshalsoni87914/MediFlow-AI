import math
from typing import Any

from bson import ObjectId


async def find_doc_by_id(collection: Any, doc_id: str) -> dict[str, Any] | None:
    """Find a document by string `_id` or ObjectId `_id`."""
    doc = await collection.find_one({"_id": doc_id})
    if doc is None and ObjectId.is_valid(doc_id):
        doc = await collection.find_one({"_id": ObjectId(doc_id)})
    return doc


async def paginate_query(
    collection: Any,
    query: dict[str, Any],
    *,
    sort: list[tuple[str, int]],
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int, int]:
    """Fetch a sorted, paginated slice from a collection and return (docs, total, pages)."""
    total = await collection.count_documents(query)
    pages = math.ceil(total / page_size) if total > 0 else 0
    skip = (page - 1) * page_size
    cursor = collection.find(query).sort(sort).skip(skip).limit(page_size)
    docs = await cursor.to_list(length=page_size)
    return docs, total, pages
