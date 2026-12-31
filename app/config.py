import logging
import os
from typing import Literal
from urllib.parse import quote_plus
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env file."""

    DATABASE_URL: str = ""
    MYSQLHOST: str = ""
    MYSQLPORT: str = "3306"
    MYSQLUSER: str = ""
    MYSQLPASSWORD: str = ""
    MYSQLDATABASE: str = ""

    DATA_SOURCE: Literal["mock", "google_places", "playwright_scraper"] = "mock"
    GOOGLE_PLACES_API_KEY: str = ""
    SCRAPER_HEADLESS: bool = True
    EMAIL_ENRICHMENT_PROVIDER: Literal["none", "hunter", "apollo"] = "none"
    EMAIL_ENRICHMENT_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    OPENAI_API_KEY: str = ""

    ALLOWED_ORIGINS: str = ""
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    DEFAULT_ADMIN_EMAIL: str = ""
    DEFAULT_ADMIN_PASSWORD: str = ""
    SUPER_ADMIN_EMAIL: str = ""
    SUPER_ADMIN_PASSWORD: str = ""
    SUPER_ADMIN_NAME: str = "Super Admin"
    JWT_SECRET_KEY: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def resolved_database_url(self) -> str:
        """Build SQLAlchemy PyMySQL URL from DATABASE_URL or Railway MYSQL* env vars."""
        raw_url = (self.DATABASE_URL or "").strip()
        if raw_url:
            if raw_url.startswith("mysql://"):
                return raw_url.replace("mysql://", "mysql+pymysql://", 1)
            return raw_url

        if self.MYSQLHOST and self.MYSQLUSER and self.MYSQLDATABASE:
            user = quote_plus(self.MYSQLUSER)
            password = quote_plus(self.MYSQLPASSWORD or "")
            port = self.MYSQLPORT or "3306"
            return f"mysql+pymysql://{user}:{password}@{self.MYSQLHOST}:{port}/{self.MYSQLDATABASE}"

        return "mysql+pymysql://root:password@localhost:3306/lead_finder"

    @property
    def cors_origins_list(self) -> list[str]:
        raw = self.ALLOWED_ORIGINS.strip() or self.CORS_ORIGINS.strip()
        return [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]


settings = Settings()

if not settings.DEFAULT_ADMIN_EMAIL or not settings.DEFAULT_ADMIN_PASSWORD:
    logger.warning(
        "DEFAULT_ADMIN_EMAIL or DEFAULT_ADMIN_PASSWORD is not set; "
        "default admin seeding and login will be disabled until configured."
    )

if os.getenv("RAILWAY_ENVIRONMENT") and not settings.JWT_SECRET_KEY:
    logger.warning(
        "JWT_SECRET_KEY is not set in production environment."
    )
