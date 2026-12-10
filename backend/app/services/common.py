import math
from collections.abc import Sequence
from typing import Any

from app.core.database import DatabaseSession


async def find_row_by_id(
    db: DatabaseSession,
    table: str,
    row_id: str,
) -> dict[str, Any] | None:
    """Fetch a single row from `table` by primary key `id`."""
    return await db.fetch_one(f"SELECT * FROM {table} WHERE id = %s", (row_id,))


async def paginate_sql(
    db: DatabaseSession,
    table: str,
    *,
    where_clauses: Sequence[str] = (),
    params: Sequence[Any] = (),
    order_by: str,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int, int]:
    """Execute a sorted, paginated SQL query and return `(rows, total, pages)`."""
    where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    count_row = await db.fetch_one(f"SELECT COUNT(*) AS cnt FROM {table}{where_sql}", params)
    total = int(count_row["cnt"]) if count_row else 0
    pages = math.ceil(total / page_size) if total > 0 else 0
    offset = (page - 1) * page_size
    rows = await db.fetch_all(
        f"SELECT * FROM {table}{where_sql} ORDER BY {order_by} LIMIT %s OFFSET %s",
        (*params, page_size, offset),
    )
    return rows, total, pages
