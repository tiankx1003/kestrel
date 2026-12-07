"""Application settings, loaded from environment variables."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration. Environment variable names are upper-cased field names."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "kestrel"
    log_level: str = "INFO"
    log_bodies: bool = False

    opensearch_url: str = "http://localhost:9200"
    opensearch_username: str | None = None
    opensearch_password: str | None = None
    opensearch_verify_certs: bool = False
    opensearch_timeout_seconds: float = Field(default=30.0, gt=0)
    opensearch_forward_auth: bool = False

    auth_required: bool = True
    auth_tokens: str = ""

    default_page_size: int = Field(default=10, ge=0)
    max_page_size: int = Field(default=1000, gt=0)
    max_result_window: int = Field(default=10_000, gt=0)
    max_bulk_docs: int = Field(default=1000, gt=0)
    max_delete_ids: int = Field(default=10_000, gt=0)
    max_query_depth: int = Field(default=32, gt=0)
    max_bool_clauses: int = Field(default=256, gt=0)
    max_body_bytes: int = Field(default=10_485_760, gt=0)

    @property
    def token_set(self) -> frozenset[str]:
        """Parsed AUTH_TOKENS, tolerant of whitespace and empty entries."""
        return frozenset(item.strip() for item in self.auth_tokens.split(",") if item.strip())

    def summary(self) -> dict[str, object]:
        """Configuration summary safe for logs: never contains tokens or passwords."""
        return {
            "app_name": self.app_name,
            "opensearch_url": self.opensearch_url,
            "auth_required": self.auth_required,
            "auth_token_count": len(self.token_set),
            "limits": {
                "default_page_size": self.default_page_size,
                "max_page_size": self.max_page_size,
                "max_result_window": self.max_result_window,
                "max_bulk_docs": self.max_bulk_docs,
                "max_delete_ids": self.max_delete_ids,
                "max_query_depth": self.max_query_depth,
                "max_bool_clauses": self.max_bool_clauses,
                "max_body_bytes": self.max_body_bytes,
            },
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
