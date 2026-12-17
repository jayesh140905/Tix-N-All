from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "TixEngine"
    database_url: str = "postgresql+asyncpg://tixengine:tixengine@localhost:5432/tixengine"
    redis_url: str = "redis://localhost:6379/0"
    hold_ttl_seconds: int = 300
    expiry_cleanup_interval_seconds: int = 10
    expiry_cleanup_batch_size: int = 500
    seat_cache_ttl_seconds: int = 30
    lock_strategy: Literal["postgres_pessimistic", "postgres_optimistic", "redis_lua"] = (
        "postgres_pessimistic"
    )


settings = Settings()
