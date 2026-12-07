"""Application configuration (minimal placeholder, completed in task 02)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "kestrel"
    opensearch_url: str = "http://localhost:9200"


@lru_cache
def get_settings() -> Settings:
    return Settings()
