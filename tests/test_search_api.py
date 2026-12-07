"""Search endpoint behaviour (SPEC 4.6, task 05)."""

from __future__ import annotations

import re

import httpx
import pytest
import respx

OS = "http://os.test"
SEARCH_URL = f"{OS}/demo/_search"
AUTH = {"Authorization": "Bearer dev-token"}
LOG_ID_RE = re.compile(r"^[0-9a-f]{32}$")

UPSTREAM_PAYLOAD = {
    "took": 7,
    "timed_out": False,
    "hits": {
        "total": {"value": 1, "relation": "eq"},
        "max_score": 0.5,
        "hits": [
            {
                "_index": "demo",
                "_id": "a1",
                "_score": 0.5,
                "_source": {"a": {"b": [1, None]}, "tags": ["x", "y"]},
            }
        ],
    },
    "aggregations": {"by_tag": {"buckets": []}},
    "_shards": {"total": 1},
}


@pytest.fixture
def app(build_app):
    return build_app(OPENSEARCH_URL=OS)


@respx.mock
async def test_search_passthrough(app, make_client):
    respx.post(SEARCH_URL).mock(return_value=httpx.Response(200, json=UPSTREAM_PAYLOAD))
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search",
            json={"query": {"match_all": {}}, "size": 5},
            headers=AUTH,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["took"] == 7
    assert data["timed_out"] is False
    assert data["hits"] == UPSTREAM_PAYLOAD["hits"]
    assert data["aggregations"] == {"by_tag": {"buckets": []}}
    assert "_shards" not in data
    assert LOG_ID_RE.match(data["log_id"])
    assert response.headers["X-Log-Id"] == data["log_id"]


@respx.mock
async def test_debug_returns_compiled_dsl(app, make_client):
    respx.post(SEARCH_URL).mock(return_value=httpx.Response(200, json=UPSTREAM_PAYLOAD))
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search",
            json={
                "query": {"semantic": {"field": "embedding", "vector": [0.1, 0.2]}},
                "debug": {"return_dsl": True},
            },
            headers=AUTH,
        )
    data = response.json()["data"]
    assert "knn" in data["request"]["query"]
    assert data["request"]["size"] == 10
    assert "debug" not in data["request"]


@respx.mock
async def test_missing_index_returns_404(app, make_client):
    respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(
            404,
            json={"error": {"type": "index_not_found_exception", "reason": "no such index"}},
        )
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 40400
    assert LOG_ID_RE.match(body["data"]["log_id"])


@respx.mock
async def test_upstream_failure_returns_502(app, make_client):
    respx.post(SEARCH_URL).mock(return_value=httpx.Response(500, json={"error": {}}))
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    assert response.status_code == 502
    assert response.json()["code"] == 50200


async def test_missing_auth_returns_401(app, make_client):
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}
        )
    assert response.status_code == 401
    assert response.json()["code"] == 40100


@respx.mock
async def test_invalid_index_never_reaches_upstream(app, make_client):
    route = respx.post(f"{OS}/Demo/_search")
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/Demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    assert response.status_code == 422
    assert route.call_count == 0


@respx.mock
async def test_size_limit_is_enforced_before_upstream(build_app, make_client):
    app = build_app(OPENSEARCH_URL=OS, MAX_PAGE_SIZE="50")
    route = respx.post(SEARCH_URL)
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"size": 51}, headers=AUTH
        )
    assert response.status_code == 422
    assert "size" in response.json()["msg"]
    assert route.call_count == 0


@respx.mock
async def test_script_query_is_rejected(app, make_client):
    route = respx.post(SEARCH_URL)
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search",
            json={"query": {"script": {"script": "true"}}},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert "脚本" in response.json()["msg"]
    assert route.call_count == 0


async def test_unknown_top_level_field_is_rejected(app, make_client):
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search",
            json={"query": {"match_all": {}}, "nope": 1},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert response.json()["code"] == 42200
