"""Unified response envelope (SPEC 2.3)."""

from __future__ import annotations

from typing import Any

from fastapi.responses import JSONResponse

from app.logging import log_id_ctx


class KestrelJSONResponse(JSONResponse):
    """Injects data.log_id into every envelope response.

    Using a response class (instead of buffering middleware) keeps streaming
    responses untouched and makes the injection impossible to forget in a route.
    """

    def render(self, content: Any) -> bytes:
        if isinstance(content, dict):
            data = content.get("data")
            if isinstance(data, dict):
                data.setdefault("log_id", log_id_ctx.get())
        return super().render(content)


def ok(data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"code": 0, "msg": "success", "data": data or {}}


def fail(
    code: int,
    msg: str,
    *,
    errors: list[dict[str, Any]] | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = dict(data or {})
    if errors is not None:
        payload["errors"] = errors
    return {"code": code, "msg": msg, "data": payload}
