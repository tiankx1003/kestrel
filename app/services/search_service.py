"""Search orchestration: build body, call upstream, shape the response (SPEC 4.6)."""

from __future__ import annotations

from typing import Any

from app.clients.opensearch import OpenSearchClient
from app.config import Settings
from app.models.search import SearchRequest
from app.services.query_builder import build_search_body


async def search_documents(
    index: str,
    request: SearchRequest,
    *,
    client: OpenSearchClient,
    settings: Settings,
) -> dict[str, Any]:
    result = build_search_body(index, request, settings)
    payload = await client.search(result.index, result.body)

    data: dict[str, Any] = {
        "took": payload.get("took"),
        "timed_out": payload.get("timed_out", False),
        "hits": payload.get("hits", {}),
    }
    if "aggregations" in payload:
        data["aggregations"] = payload["aggregations"]
    if request.debug is not None and request.debug.return_dsl:
        data["request"] = result.body
    return data
