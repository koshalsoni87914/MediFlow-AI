from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application environment configuration."""

    MONGODB_URI: str = ""
    DB_NAME: str = "mediflow_ai"
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_TIMEOUT_SECONDS: float = 10.0
    FRONTEND_ORIGIN: str = "http://localhost:5173"
    FRONTEND_ORIGIN_REGEX: str | None = None

    @property
    def cors_origins(self) -> list[str]:
        """Parse comma-separated FRONTEND_ORIGIN values and strip trailing slashes."""
        return [
            origin.strip().rstrip("/")
            for origin in self.FRONTEND_ORIGIN.split(",")
            if origin.strip()
        ]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
