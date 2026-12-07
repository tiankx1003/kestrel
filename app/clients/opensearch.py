"""Async HTTP client for the upstream OpenSearch cluster (SPEC 2.4, task 03)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import Request

from app.auth import auth_header_ctx
from app.config import Settings, get_settings
from app.errors import NotFoundError, UpstreamError, UpstreamTimeoutError
from app.logging import log_id_ctx


class OpenSearchClient:
    """Thin transport wrapper: connection pooling, auth, timeouts, error mapping."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        auth: tuple[str, str] | None = None
        if settings.opensearch_username and settings.opensearch_password:
            auth = (settings.opensearch_username, settings.opensearch_password)
        self._client = httpx.AsyncClient(
            base_url=settings.opensearch_url.rstrip("/"),
            timeout=settings.opensearch_timeout_seconds,
            verify=settings.opensearch_verify_certs,
            auth=auth,
            headers={"Accept": "application/json"},
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    # -- public API ---------------------------------------------------------

    async def create_index(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PUT", f"/{_path(index)}", json=body)

    async def get_index(self, index: str) -> dict[str, Any]:
        return await self._request("GET", f"/{_path(index)}")

    async def put_mapping(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PUT", f"/{_path(index)}/_mapping", json=body)

    async def delete_index(self, index: str) -> dict[str, Any]:
        return await self._request("DELETE", f"/{_path(index)}")

    async def bulk(
        self,
        index: str,
        ndjson: str,
        *,
        refresh: str | None = None,
    ) -> dict[str, Any]:
        params = {"refresh": refresh} if refresh not in (None, "") else None
        return await self._request(
            "POST",
            "/_bulk",
            content=ndjson.encode("utf-8"),
            content_type="application/x-ndjson",
            params=params,
        )

    async def search(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/{_path(index)}/_search", json=body)

    async def delete_by_query(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/{_path(index)}/_delete_by_query", json=body)

    async def cluster_health(self) -> dict[str, Any]:
        return await self._request("GET", "/_cluster/health", timeout=2.0)

    # -- internals ----------------------------------------------------------

    def _headers(self, content_type: str) -> dict[str, str]:
        headers = {"Content-Type": content_type}
        if self._settings.opensearch_forward_auth:
            raw = auth_header_ctx.get()
            if raw:
                headers["Authorization"] = raw
        log_id = log_id_ctx.get()
        if log_id:
            headers["X-Opaque-Id"] = log_id
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        content: bytes | None = None,
        content_type: str = "application/json",
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(
                method,
                path,
                json=json,
                content=content,
                params=params,
                headers=self._headers(content_type),
                timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
            )
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError() from exc
        except httpx.TransportError as exc:
            raise UpstreamError("上游不可达") from exc

        if response.status_code >= 400:
            raise _map_error(response)

        if not response.content:
            return {}
        try:
            parsed = response.json()
        except ValueError as exc:
            raise UpstreamError("上游返回了非 JSON 响应") from exc
        if not isinstance(parsed, dict):
            raise UpstreamError("上游响应结构异常")
        return parsed


def _path(index: str) -> str:
    return quote(index, safe="")


def _map_error(response: httpx.Response) -> Exception:
    error_type = ""
    reason = ""
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            error_type = str(error.get("type", ""))
            reason = str(error.get("reason", ""))
        elif isinstance(error, str):
            reason = error
    status = response.status_code

    if status == 404 or error_type == "index_not_found_exception":
        return NotFoundError(reason or "索引不存在")
    if status >= 500:
        return UpstreamError("上游服务错误", http_status=502, code=50200)
    return UpstreamError(
        reason or f"上游返回 {status}",
        http_status=status,
        code=status * 100,
    )


def get_os_client(request: Request) -> OpenSearchClient:
    """Lazily create one client per application instance."""
    existing = getattr(request.app.state, "os_client", None)
    if isinstance(existing, OpenSearchClient):
        return existing
    settings = getattr(request.app.state, "settings", None) or get_settings()
    client = OpenSearchClient(settings)
    request.app.state.os_client = client
    return client


@asynccontextmanager
async def client_lifespan(application) -> AsyncIterator[None]:
    yield
    client = getattr(application.state, "os_client", None)
    if isinstance(client, OpenSearchClient):
        await client.aclose()
