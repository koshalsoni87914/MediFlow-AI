from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    DATABASE_URL: str = ""
    DB_NAME: str = "postgres"
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_TIMEOUT_SECONDS: float = 10.0
    FRONTEND_ORIGIN: str = "http://localhost:5173"
    FRONTEND_ORIGIN_REGEX: str | None = None
    SERVE_FRONTEND: bool = False
    FRONTEND_DIST_DIR: str = "../frontend/dist"
    AUTO_SEED_SCENARIO: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        """Parse comma-separated allowed CORS origins without trailing slashes."""
        origins = [
            origin.strip().rstrip("/")
            for origin in self.FRONTEND_ORIGIN.split(",")
            if origin.strip()
        ]
        return origins or ["http://localhost:5173"]


settings = Settings()
