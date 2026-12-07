"""Request models for bulk write and delete endpoints (SPEC 6)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import ensure_field_name

MAX_DOC_ID_LENGTH = 512


class BulkWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    docs: list[dict[str, Any]] = Field(min_length=1)
    id_field: str | None = None
    refresh: str = "false"

    @field_validator("id_field")
    @classmethod
    def _check_id_field(cls, value: str | None) -> str | None:
        if value is not None:
            ensure_field_name(value)
        return value

    @field_validator("refresh", mode="before")
    @classmethod
    def _normalize_refresh(cls, value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        if value in ("true", "false", "wait_for"):
            return str(value)
        raise ValueError("refresh 只能是 true/false/wait_for")


class DeleteByQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: dict[str, Any]
    refresh: bool = False
    conflicts: Literal["abort", "proceed"] = "abort"
    max_docs: int | None = Field(default=None, ge=1)


class DeleteByIdsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(min_length=1)
    refresh: bool = False

    @field_validator("ids")
    @classmethod
    def _check_ids(cls, value: list[str]) -> list[str]:
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("ids 只能包含非空字符串")
            if len(item) > MAX_DOC_ID_LENGTH:
                raise ValueError(f"文档 ID 长度不能超过 {MAX_DOC_ID_LENGTH}")
        return value
