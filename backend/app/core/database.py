import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
import logging
import queue
import sqlite3
import ssl
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import aiosqlite
import pg8000.dbapi

from app.core.config import settings
from app.db.tables import SCHEMA_STATEMENTS, normalize_row, serialize_param

logger = logging.getLogger(__name__)


class DatabaseError(Exception):
    """Base error raised for database failures."""


class UniqueConstraintError(DatabaseError):
    """Raised when a unique key / constraint is violated."""


class CheckConstraintError(DatabaseError):
    """Raised when a CHECK constraint is violated."""


def _map_sqlite_error(exc: sqlite3.Error) -> DatabaseError:
    msg = str(exc)
    lowered = msg.lower()
    if "unique constraint" in lowered:
        return UniqueConstraintError(msg)
    if "check constraint" in lowered:
        return CheckConstraintError(msg)
    return DatabaseError(msg)


def _map_pg_error(exc: Exception) -> DatabaseError:
    msg = str(exc)
    sqlstate = None
    if getattr(exc, "args", None):
        first = exc.args[0]
        if isinstance(first, dict):
            sqlstate = first.get("C")
    if sqlstate == "23505" or "duplicate key" in msg.lower():
        return UniqueConstraintError(msg)
    if sqlstate == "23514" or "check constraint" in msg.lower():
        return CheckConstraintError(msg)
    return DatabaseError(msg)


def _parse_database_url(raw_url: str) -> dict[str, Any]:
    """Parse a Supabase/PostgreSQL or SQLite URL."""
    cleaned = raw_url.strip()
    if cleaned.startswith("sqlite+aiosqlite://"):
        cleaned = "sqlite://" + cleaned[len("sqlite+aiosqlite://") :]

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme == "sqlite":
        if cleaned in {"sqlite:///:memory:", "sqlite://:memory:"}:
            return {"kind": "sqlite", "path": ":memory:", "db_name": "sqlite_memory"}
        if cleaned.startswith("sqlite:///"):
            path = cleaned[len("sqlite:///") :]
        else:
            path = parsed.path or ""
            if path.startswith("/") and len(path) >= 3 and path[2] == ":":
                path = path[1:]
        return {"kind": "sqlite", "path": path or ":memory:", "db_name": path or "sqlite"}

    if scheme not in {"postgres", "postgresql", "postgresql+pg8000", "postgresql+psycopg"}:
        raise ValueError(f"Unsupported DATABASE_URL scheme '{scheme}'")

    qs = parse_qs(parsed.query)
    sslmode = (qs.get("sslmode", [""])[0] or "").lower()
    hostname = parsed.hostname or "localhost"
    use_ssl = sslmode != "disable" and (
        sslmode in {"require", "verify-ca", "verify-full"}
        or hostname not in {"localhost", "127.0.0.1"}
    )
    db_name = parsed.path.lstrip("/") or settings.DB_NAME or "postgres"
    return {
        "kind": "postgres",
        "host": hostname,
        "port": parsed.port or 5432,
        "user": unquote(parsed.username or "postgres"),
        "password": unquote(parsed.password or ""),
        "database": db_name,
        "use_ssl": use_ssl,
        "db_name": db_name,
    }


class DatabaseSession:
    """Unified async SQL session for Supabase PostgreSQL (`pg8000`) and SQLite (`aiosqlite`)."""

    def __init__(self, manager: "DatabaseManager") -> None:
        self._manager = manager
        self._sqlite_conn: aiosqlite.Connection | None = None
        self._pg_conn: pg8000.dbapi.Connection | None = None
        self._in_txn = False

    @property
    def is_postgres(self) -> bool:
        return self._manager.kind == "postgres"

    def _prepare_sql(self, sql: str) -> str:
        if self.is_postgres:
            return sql
        return sql.replace("%s", "?")

    def _prepare_params(self, params: Sequence[Any]) -> tuple[Any, ...]:
        return tuple(serialize_param(p, is_postgres=self.is_postgres) for p in params)

    async def _acquire_sqlite(self) -> aiosqlite.Connection:
        assert self._manager._sqlite_path is not None
        if self._manager._shared_sqlite_conn is not None:
            return self._manager._shared_sqlite_conn
        if self._sqlite_conn is None:
            self._sqlite_conn = await aiosqlite.connect(
                self._manager._sqlite_path,
                timeout=30.0,
            )
            self._sqlite_conn.row_factory = sqlite3.Row
        return self._sqlite_conn

    def _acquire_pg_sync(self) -> pg8000.dbapi.Connection:
        if self._pg_conn is None:
            self._pg_conn = self._manager._checkout_pg_sync()
        return self._pg_conn

    async def close(self) -> None:
        if self._sqlite_conn is not None:
            if self._in_txn:
                try:
                    await self._sqlite_conn.rollback()
                except Exception:
                    pass
            await self._sqlite_conn.close()
            self._sqlite_conn = None
        if self._pg_conn is not None:
            conn = self._pg_conn
            self._pg_conn = None
            in_txn = self._in_txn
            self._in_txn = False
            await asyncio.to_thread(self._manager._return_pg_sync, conn, in_txn)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator["DatabaseSession"]:
        """Open an ACID write transaction, committing on clean exit or rolling back on error."""
        if self.is_postgres:
            conn = await asyncio.to_thread(self._acquire_pg_sync)
            self._in_txn = True
            try:
                yield self
                await asyncio.to_thread(conn.commit)
            except Exception as exc:
                try:
                    await asyncio.to_thread(conn.rollback)
                except Exception:
                    pass
                if isinstance(exc, pg8000.dbapi.Error):
                    raise _map_pg_error(exc) from exc
                raise
            finally:
                self._in_txn = False
        else:
            async with self._manager._sqlite_write_lock:
                conn = await self._acquire_sqlite()
                self._in_txn = True
                try:
                    await conn.execute("BEGIN IMMEDIATE")
                    yield self
                    await conn.commit()
                except sqlite3.Error as exc:
                    try:
                        await conn.rollback()
                    except Exception:
                        pass
                    raise _map_sqlite_error(exc) from exc
                except Exception:
                    try:
                        await conn.rollback()
                    except Exception:
                        pass
                    raise
                finally:
                    self._in_txn = False

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        query = self._prepare_sql(sql)
        bound = self._prepare_params(params)
        if self.is_postgres:
            def _run() -> list[dict[str, Any]]:
                conn = self._acquire_pg_sync()
                cur = conn.cursor()
                try:
                    cur.execute(query, bound)
                    cols = [d[0] for d in (cur.description or [])]
                    rows = [normalize_row(dict(zip(cols, rec))) for rec in cur.fetchall()]
                    if not self._in_txn:
                        conn.commit()
                    return rows
                except pg8000.dbapi.Error as exc:
                    if not self._in_txn:
                        conn.rollback()
                    raise _map_pg_error(exc) from exc
                finally:
                    cur.close()

            return await asyncio.to_thread(_run)

        conn = await self._acquire_sqlite()
        try:
            async with conn.execute(query, bound) as cur:
                rows = await cur.fetchall()
                return [normalize_row(dict(r)) for r in rows]
        except sqlite3.Error as exc:
            raise _map_sqlite_error(exc) from exc

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        query = self._prepare_sql(sql)
        bound = self._prepare_params(params)
        if self.is_postgres:
            def _run() -> dict[str, Any] | None:
                conn = self._acquire_pg_sync()
                cur = conn.cursor()
                try:
                    cur.execute(query, bound)
                    rec = cur.fetchone()
                    cols = [d[0] for d in (cur.description or [])]
                    if not self._in_txn:
                        conn.commit()
                    return normalize_row(dict(zip(cols, rec))) if rec is not None else None
                except pg8000.dbapi.Error as exc:
                    if not self._in_txn:
                        conn.rollback()
                    raise _map_pg_error(exc) from exc
                finally:
                    cur.close()

            return await asyncio.to_thread(_run)

        async def _sqlite_fetch_one() -> dict[str, Any] | None:
            conn = await self._acquire_sqlite()
            try:
                async with conn.execute(query, bound) as cur:
                    row = await cur.fetchone()
                    out = normalize_row(dict(row)) if row is not None else None
                if conn.in_transaction and not self._in_txn:
                    await conn.commit()
                return out
            except sqlite3.Error as exc:
                if conn.in_transaction and not self._in_txn:
                    await conn.rollback()
                raise _map_sqlite_error(exc) from exc

        is_write = query.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        if is_write and not self._in_txn:
            async with self._manager._sqlite_write_lock:
                return await _sqlite_fetch_one()
        return await _sqlite_fetch_one()

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        query = self._prepare_sql(sql)
        bound = self._prepare_params(params)
        if self.is_postgres:
            def _run() -> int:
                conn = self._acquire_pg_sync()
                cur = conn.cursor()
                try:
                    cur.execute(query, bound)
                    count = cur.rowcount
                    if not self._in_txn:
                        conn.commit()
                    return count
                except pg8000.dbapi.Error as exc:
                    if not self._in_txn:
                        conn.rollback()
                    raise _map_pg_error(exc) from exc
                finally:
                    cur.close()

            return await asyncio.to_thread(_run)

        async def _exec_sqlite() -> int:
            conn = await self._acquire_sqlite()
            try:
                cur = await conn.execute(query, bound)
                count = cur.rowcount
                if not self._in_txn:
                    await conn.commit()
                return count
            except sqlite3.Error as exc:
                if not self._in_txn:
                    await conn.rollback()
                raise _map_sqlite_error(exc) from exc

        if self._in_txn:
            return await _exec_sqlite()
        async with self._manager._sqlite_write_lock:
            return await _exec_sqlite()

    async def execute_many(self, sql: str, param_rows: Sequence[Sequence[Any]]) -> None:
        if not param_rows:
            return
        query = self._prepare_sql(sql)
        bound_rows = [self._prepare_params(row) for row in param_rows]
        if self.is_postgres:
            def _run() -> None:
                conn = self._acquire_pg_sync()
                cur = conn.cursor()
                try:
                    cur.executemany(query, bound_rows)
                    if not self._in_txn:
                        conn.commit()
                except pg8000.dbapi.Error as exc:
                    if not self._in_txn:
                        conn.rollback()
                    raise _map_pg_error(exc) from exc
                finally:
                    cur.close()

            await asyncio.to_thread(_run)
            return

        async def _exec_sqlite() -> None:
            conn = await self._acquire_sqlite()
            try:
                await conn.executemany(query, bound_rows)
                if not self._in_txn:
                    await conn.commit()
            except sqlite3.Error as exc:
                if not self._in_txn:
                    await conn.rollback()
                raise _map_sqlite_error(exc) from exc

        if self._in_txn:
            await _exec_sqlite()
        else:
            async with self._manager._sqlite_write_lock:
                await _exec_sqlite()


class DatabaseManager:
    """Manages connections, schema setup, and health checks for Supabase PostgreSQL."""

    def __init__(self) -> None:
        self.kind: str = "postgres"
        self.db_name: str = settings.DB_NAME
        self.last_error: str | None = None
        self._pg_params: dict[str, Any] | None = None
        self._pg_pool: queue.LifoQueue[pg8000.dbapi.Connection] = queue.LifoQueue(maxsize=16)
        self._sqlite_path: str | None = None
        self._shared_sqlite_conn: aiosqlite.Connection | None = None
        self._sqlite_write_lock = asyncio.Lock()
        self._configured_url: str = ""

    def _create_pg_conn_sync(self) -> pg8000.dbapi.Connection:
        assert self._pg_params is not None
        ssl_ctx = ssl.create_default_context() if self._pg_params["use_ssl"] else None
        conn = pg8000.dbapi.connect(
            host=self._pg_params["host"],
            port=self._pg_params["port"],
            user=self._pg_params["user"],
            password=self._pg_params["password"],
            database=self._pg_params["database"],
            ssl_context=ssl_ctx,
            timeout=15,
            tcp_keepalive=True,
        )
        return conn

    def _checkout_pg_sync(self) -> pg8000.dbapi.Connection:
        while True:
            try:
                conn = self._pg_pool.get_nowait()
            except queue.Empty:
                return self._create_pg_conn_sync()
            try:
                cur = conn.cursor()
                cur.execute("SELECT 1")
                cur.close()
                conn.commit()
                return conn
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass

    def _return_pg_sync(self, conn: pg8000.dbapi.Connection, rollback: bool = False) -> None:
        if rollback:
            try:
                conn.rollback()
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
                return
        try:
            self._pg_pool.put_nowait(conn)
        except queue.Full:
            try:
                conn.close()
            except Exception:
                pass

    async def ensure_schema(self) -> None:
        """Create all tables, constraints, and indexes idempotently."""
        session = self.create_session()
        try:
            for stmt in SCHEMA_STATEMENTS:
                await session.execute(stmt)
        finally:
            await session.close()

    async def connect(self, database_url: str | None = None) -> None:
        """Initialize the database pool/connection, ping, and ensure schema."""
        raw_url = (database_url if database_url is not None else settings.DATABASE_URL).strip()
        self._configured_url = raw_url
        if not raw_url:
            self.kind = "postgres"
            self.db_name = settings.DB_NAME
            self._pg_params = None
            self._sqlite_path = None
            self.last_error = "DATABASE_URL is not set"
            logger.info("Skipping database connection: DATABASE_URL is empty.")
            return

        cfg = _parse_database_url(raw_url)
        self.kind = cfg["kind"]
        self.db_name = cfg["db_name"]

        if cfg["kind"] == "sqlite":
            self._sqlite_path = cfg["path"]
            if cfg["path"] == ":memory:":
                self._shared_sqlite_conn = await aiosqlite.connect(":memory:", timeout=30.0)
                self._shared_sqlite_conn.row_factory = sqlite3.Row
            await self.ensure_schema()
            self.last_error = None
            logger.info("Connected to SQLite database '%s' and ensured schema.", self.db_name)
            return

        self._pg_params = cfg
        try:
            session = self.create_session()
            try:
                await session.fetch_one("SELECT 1 AS ok")
            finally:
                await session.close()
            await self.ensure_schema()
            self.last_error = None
            logger.info("Connected to Supabase/PostgreSQL '%s' and ensured schema.", self.db_name)
        except Exception as exc:
            self.last_error = type(exc).__name__
            logger.warning("Database connection/schema check failed (%s).", type(exc).__name__)

    async def close(self) -> None:
        """Close all pooled connections cleanly."""
        if self._shared_sqlite_conn is not None:
            await self._shared_sqlite_conn.close()
            self._shared_sqlite_conn = None
        while True:
            try:
                conn = self._pg_pool.get_nowait()
                conn.close()
            except queue.Empty:
                break
            except Exception:
                pass
        self._pg_params = None
        self._sqlite_path = None

    def create_session(self) -> DatabaseSession:
        """Create an async DatabaseSession bound to this manager."""
        if not self._configured_url:
            raise RuntimeError("Database is not initialized. Configure DATABASE_URL first.")
        return DatabaseSession(self)

    async def check_health(self) -> dict[str, str | bool | None]:
        """Run SELECT 1 and return sanitized database connectivity status."""
        if not settings.DATABASE_URL.strip() or not self._configured_url:
            return {
                "configured": False,
                "status": "not_configured",
                "db_name": self.db_name,
                "detail": "DATABASE_URL is not set",
            }

        try:
            session = self.create_session()
            try:
                await session.fetch_one("SELECT 1 AS ok")
            finally:
                await session.close()
            self.last_error = None
            return {
                "configured": True,
                "status": "connected",
                "db_name": self.db_name,
                "detail": None,
            }
        except Exception as exc:
            self.last_error = type(exc).__name__
            return {
                "configured": True,
                "status": "disconnected",
                "db_name": self.db_name,
                "detail": type(exc).__name__,
            }


db_manager = DatabaseManager()


async def get_db() -> AsyncIterator[DatabaseSession]:
    """FastAPI dependency yielding an async DatabaseSession."""
    session = db_manager.create_session()
    try:
        yield session
    finally:
        await session.close()
