"""Authorization: exactly one header, `Authorization: Bearer <token>` (SPEC 2.2)."""

from __future__ import annotations

import hmac
from contextvars import ContextVar

from fastapi import Depends, Header

from app.config import Settings, get_settings
from app.errors import UnauthorizedError

# Raw header of the current request, used when OPENSEARCH_FORWARD_AUTH=true.
auth_header_ctx: ContextVar[str | None] = ContextVar("auth_header", default=None)


def extract_bearer(value: str | None) -> str | None:
    if not value:
        return None
    parts = value.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


async def require_auth(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> str | None:
    """FastAPI dependency. Returns the raw token when authentication is enabled."""
    if not settings.auth_required:
        return None
    token = extract_bearer(authorization)
    if token is None:
        raise UnauthorizedError(
            "缺少或非法的 Authorization 头，期望格式：Bearer <token>",
            code=40100,
        )
    if not any(hmac.compare_digest(token, known) for known in settings.token_set):
        raise UnauthorizedError("token 无效", code=40101)
    return token
