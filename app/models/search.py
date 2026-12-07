"""Request models for the search endpoint (SPEC 4.1)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class DebugOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    return_dsl: bool = False


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    query: dict[str, Any] | None = None
    source: bool | list[str] | dict[str, Any] | None = Field(default=None, alias="_source")
    sort: list[Any] | None = None
    from_: int | None = Field(default=None, alias="from", ge=0)
    size: int | None = Field(default=None, ge=0)
    aggs: dict[str, Any] | None = None
    track_total_hits: bool | int | None = None
    highlight: dict[str, Any] | None = None
    min_score: float | None = None
    search_after: list[Any] | None = None
    timeout: str | None = None
    explain: bool | None = None
    debug: DebugOptions | None = None
