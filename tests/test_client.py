"""Upstream client behaviour: transport, error mapping, auth forwarding (task 03)."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.auth import auth_header_ctx
from app.clients.opensearch import OpenSearchClient
from app.config import Settings
from app.errors import NotFoundError, UpstreamError, UpstreamTimeoutError
from app.logging import bind_log_id, new_log_id

OS_URL = "http://os.test"


@pytest.fixture
async def client():
    instance = OpenSearchClient(Settings(opensearch_url=OS_URL, auth_required=False))
    yield instance
    await instance.aclose()


@respx.mock
async def test_search_success(client: OpenSearchClient):
    route = respx.post(f"{OS_URL}/demo/_search").mock(
        return_value=httpx.Response(200, json={"took": 3, "hits": {"total": {"value": 0}}})
    )
    result = await client.search("demo", {"query": {"match_all": {}}})
    assert result["took"] == 3
    assert route.called
    assert route.calls.last.request.headers["content-type"] == "application/json"


@respx.mock
async def test_missing_index_maps_to_404(client: OpenSearchClient):
    respx.get(f"{OS_URL}/demo").mock(
        return_value=httpx.Response(
            404,
            json={
                "error": {"type": "index_not_found_exception", "reason": "no such index [demo]"},
                "status": 404,
            },
        )
    )
    with pytest.raises(NotFoundError) as excinfo:
        await client.get_index("demo")
    assert excinfo.value.code == 40400
    assert excinfo.value.http_status == 404


@respx.mock
async def test_upstream_5xx_hides_details(client: OpenSearchClient):
    respx.post(f"{OS_URL}/demo/_search").mock(
        return_value=httpx.Response(
            500, json={"error": {"type": "boom", "reason": "Uncaught exception at Foo.java:12"}}
        )
    )
    with pytest.raises(UpstreamError) as excinfo:
        await client.search("demo", {"query": {"match_all": {}}})
    assert excinfo.value.code == 50200
    assert excinfo.value.http_status == 502
    assert "Foo.java" not in excinfo.value.msg


@respx.mock
async def test_upstream_4xx_preserves_status(client: OpenSearchClient):
    respx.put(f"{OS_URL}/demo").mock(
        return_value=httpx.Response(
            400,
            json={"error": {"type": "resource_already_exists_exception", "reason": "exists"}},
        )
    )
    with pytest.raises(UpstreamError) as excinfo:
        await client.create_index("demo", {"mappings": {}})
    assert excinfo.value.http_status == 400
    assert excinfo.value.code == 40000


@respx.mock
async def test_timeout_maps_to_504(client: OpenSearchClient):
    respx.post(f"{OS_URL}/demo/_search").mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(UpstreamTimeoutError) as excinfo:
        await client.search("demo", {})
    assert excinfo.value.code == 50400
    assert excinfo.value.http_status == 504


@respx.mock
async def test_connection_error_maps_to_502(client: OpenSearchClient):
    respx.get(f"{OS_URL}/demo").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(UpstreamError) as excinfo:
        await client.get_index("demo")
    assert excinfo.value.code == 50200


@respx.mock
async def test_bulk_uses_ndjson(client: OpenSearchClient):
    route = respx.post(f"{OS_URL}/_bulk").mock(
        return_value=httpx.Response(200, json={"took": 1, "errors": False, "items": []})
    )
    body = '{"index":{"_index":"demo"}}\n{"a":1}\n'
    await client.bulk("demo", body, refresh="true")
    request = route.calls.last.request
    assert request.headers["content-type"] == "application/x-ndjson"
    assert request.content.decode() == body
    assert request.url.params["refresh"] == "true"


@respx.mock
async def test_forward_auth_header():
    instance = OpenSearchClient(
        Settings(opensearch_url=OS_URL, opensearch_forward_auth=True, auth_required=False)
    )
    try:
        route = respx.get(f"{OS_URL}/demo").mock(return_value=httpx.Response(200, json={}))
        auth_header_ctx.set("Bearer customer-token")
        await instance.get_index("demo")
        assert route.calls.last.request.headers["authorization"] == "Bearer customer-token"
    finally:
        auth_header_ctx.set(None)
        await instance.aclose()


@respx.mock
async def test_opaque_id_carries_log_id(client: OpenSearchClient):
    route = respx.get(f"{OS_URL}/demo").mock(return_value=httpx.Response(200, json={}))
    log_id = new_log_id()
    with bind_log_id(log_id):
        await client.get_index("demo")
    assert route.calls.last.request.headers["x-opaque-id"] == log_id


@respx.mock
async def test_readyz_ok(build_app, make_client):
    app = build_app(OPENSEARCH_URL=OS_URL)
    respx.get(f"{OS_URL}/_cluster/health").mock(
        return_value=httpx.Response(200, json={"status": "green"})
    )
    async with make_client(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "cluster_status": "green"}


@respx.mock
async def test_readyz_degraded(build_app, make_client):
    app = build_app(OPENSEARCH_URL=OS_URL)
    respx.get(f"{OS_URL}/_cluster/health").mock(side_effect=httpx.ConnectError("down"))
    async with make_client(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["status"] == "degraded"
