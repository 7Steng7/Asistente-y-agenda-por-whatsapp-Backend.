"""All configuration comes from environment variables (or .env in development).

Use `get_settings()` anywhere in the app. It is read once and cached.
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    mongodb_uri: SecretStr
    mongodb_db: str = "atiende"
    session_secret: SecretStr
    password_pepper: SecretStr
    # Where the panel lives; invitation links point here.
    panel_url: str = "http://localhost:5173"
    allowed_origins: list[str] = ["http://localhost:5173"]
    redis_url: str = "redis://localhost:6379/0"

    # WhatsApp Cloud API (ADR 0007). Without them the webhook rejects every request.
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_access_token: SecretStr | None = None
    whatsapp_graph_url: str = "https://graph.facebook.com/v24.0"

    # Claude (ADR 0009). Haiku answers; Sonnet only retries what Haiku could not finish.
    anthropic_api_key: SecretStr | None = None
    assistant_model: str = "claude-haiku-5-5"
    assistant_fallback_model: str = "claude-sonnet-5-5"

    # Voyage AI embeddings for the knowledge base (ADR 0017).
    voyage_api_key: SecretStr | None = None
    voyage_model: str = "voyage-4-lite"
    voyage_url: str = "https://api.voyageai.com/v1/embeddings"

    @field_validator("session_secret", "password_pepper")
    @classmethod
    def long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(f"must have at least {MIN_SECRET_LENGTH} characters")
        return value

    @field_validator(
        "whatsapp_app_secret",
        "whatsapp_verify_token",
        "whatsapp_access_token",
        "anthropic_api_key",
        "voyage_api_key",
        mode="before",
    )
    @classmethod
    def empty_means_missing(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
