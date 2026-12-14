from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or a `.env` file."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_max_attempts: int = Field(default=3, ge=1, le=5)
    gemini_timeout_seconds: int = Field(default=60, ge=5, le=300)
    database_url: str = "sqlite:///./expenses.db"
    max_upload_mb: int = Field(default=10, ge=1, le=100)
    api_base_url: str = "http://localhost:8000"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()
