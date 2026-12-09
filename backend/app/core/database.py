import logging

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import PyMongoError

from app.core.config import settings
from app.core.indexes import ensure_indexes

logger = logging.getLogger(__name__)


class MongoManager:
    """Manages the AsyncMongoClient lifecycle and database health checks."""

    def __init__(self) -> None:
        self.client: AsyncMongoClient | None = None
        self.db: AsyncDatabase | None = None
        self.last_error: str | None = None

    async def connect(self) -> None:
        """Initialize the MongoDB client, verify connectivity, and ensure indexes."""
        uri = settings.MONGODB_URI.strip()
        if not uri:
            self.client = None
            self.db = None
            self.last_error = "MONGODB_URI is not set"
            logger.info("Skipping MongoDB connection: MONGODB_URI is empty.")
            return

        self.client = AsyncMongoClient(
            uri,
            serverSelectionTimeoutMS=3000,
            connectTimeoutMS=3000,
        )
        self.db = self.client[settings.DB_NAME]

        try:
            await self.db.command("ping")
            await ensure_indexes(self.db)
            self.last_error = None
            logger.info("Connected to MongoDB database '%s' and ensured indexes.", settings.DB_NAME)
        except PyMongoError as exc:
            self.last_error = type(exc).__name__
            logger.warning("MongoDB connection/index check failed (%s).", type(exc).__name__)

    async def close(self) -> None:
        """Close the MongoDB client if open."""
        if self.client is not None:
            await self.client.close()
        self.client = None
        self.db = None

    def get_database(self) -> AsyncDatabase:
        """Return the active AsyncDatabase or raise if uninitialized."""
        if self.db is None:
            raise RuntimeError("Database is not initialized. Configure MONGODB_URI first.")
        return self.db

    async def check_health(self) -> dict[str, str | bool | None]:
        """Ping MongoDB and return sanitized database status."""
        if not settings.MONGODB_URI.strip() or self.db is None:
            return {
                "configured": False,
                "status": "not_configured",
                "db_name": settings.DB_NAME,
                "detail": "MONGODB_URI is not set",
            }

        try:
            await self.db.command("ping")
            self.last_error = None
            return {
                "configured": True,
                "status": "connected",
                "db_name": settings.DB_NAME,
                "detail": None,
            }
        except PyMongoError as exc:
            self.last_error = type(exc).__name__
            return {
                "configured": True,
                "status": "disconnected",
                "db_name": settings.DB_NAME,
                "detail": type(exc).__name__,
            }


mongo_manager = MongoManager()


async def get_db() -> AsyncDatabase:
    """FastAPI dependency returning the active MongoDB database handle."""
    return mongo_manager.get_database()
