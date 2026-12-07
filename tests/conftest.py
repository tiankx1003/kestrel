"""Shared pytest fixtures."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.main import create_app

BASE_ENV: dict[str, Any] = {
    "AUTH_REQUIRED": "true",
    "AUTH_TOKENS": "dev-token",
    "LOG_LEVEL": "WARNING",
}


@pytest.fixture
def build_app(monkeypatch: pytest.MonkeyPatch):
    """Build a fresh app with overridden environment."""

    def _build(**env: Any):
        merged = {**BASE_ENV, **env}
        for key, value in merged.items():
            monkeypatch.setenv(key, str(value))
        get_settings.cache_clear()
        return create_app()

    yield _build
    get_settings.cache_clear()


@pytest.fixture
def make_client():
    def _make(app, **kwargs: Any) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", **kwargs)

    return _make
