from pydantic import Field, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: PostgresDsn = (
        "postgresql+asyncpg://analytics:analytics_dev@localhost:5432/analytics"
    )
    aggregation_enabled: bool = True
    aggregation_interval_seconds: float = Field(default=600, gt=0)
    aggregation_batch_size: int = Field(default=5000, ge=1, le=100000)
    aggregation_max_batches: int = Field(default=100, ge=1)
    shutdown_timeout_seconds: float = Field(default=10, gt=0)
    top_cache_ttl_seconds: float = Field(default=60, ge=0)
    top_cache_max_entries: int = Field(default=128, ge=1)
    rate_limit_requests: int = Field(default=120, ge=0)
    rate_limit_window_seconds: float = Field(default=60, gt=0)
    log_level: str = "INFO"
