from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    bot_token: str | None = None
    telegram_chat_id: int | None = None
    gemini_api_key: str
    database_url: str
    # an empty or short HMAC secret lets anyone forge tokens; generate with `openssl rand -hex 32`
    jwt_secret_key: str = Field(..., min_length=32)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    gemini_model: str = "gemini-2.5-flash"
    gemini_embed_model: str = "gemini-embedding-001"
    gemini_embed_dim: int = 768
    # per user, shared by /ask, dialogue trees and the MCP tool; see app/gemini/limits.py
    gemini_requests_per_hour: int = Field(30, ge=1)

    @field_validator("telegram_chat_id", "bot_token", mode="before")
    @classmethod
    def _empty_is_unset(cls, value):
        return None if value == "" else value

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

settings = Settings()