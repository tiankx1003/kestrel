"""Error mapping across the envelope (SPEC 2.4)."""

from __future__ import annotations

import re

import httpx
import respx

LOG_ID_RE = re.compile(r"^[0-9a-f]{32}$")
AUTH = {"Authorization": "Bearer dev-token"}


async def test_method_not_allowed(build_app, make_client):
    app = build_app()
    async with make_client(app) as client:
        response = await client.post("/healthz")
    assert response.status_code == 405
    body = response.json()
    assert body["code"] == 40500
    assert LOG_ID_RE.match(body["data"]["log_id"])


async def test_invalid_json_body(build_app, make_client):
    app = build_app()
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search",
            content=b"[]",
            headers={**AUTH, "Content-Type": "application/json"},
        )
    assert response.status_code == 422
    assert response.json()["data"]["errors"]


async def test_validation_errors_carry_locations(build_app, make_client):
    app = build_app()
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"size": "big"}, headers=AUTH
        )
    assert response.status_code == 422
    errors = response.json()["data"]["errors"]
    assert any(item["loc"] == ["body", "size"] for item in errors)


@respx.mock
async def test_upstream_timeout_maps_to_504(build_app, make_client):
    app = build_app(OPENSEARCH_URL="http://os.test")
    respx.post("http://os.test/demo/_search").mock(side_effect=httpx.ConnectTimeout("slow"))
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    assert response.status_code == 504
    assert response.json()["code"] == 50400


@respx.mock
async def test_upstream_unreachable_maps_to_502(build_app, make_client):
    app = build_app(OPENSEARCH_URL="http://os.test")
    respx.post("http://os.test/demo/_search").mock(side_effect=httpx.ConnectError("down"))
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    assert response.status_code == 502
    assert response.json()["code"] == 50200


@respx.mock
async def test_upstream_4xx_preserves_status(build_app, make_client):
    app = build_app(OPENSEARCH_URL="http://os.test")
    respx.post("http://os.test/demo/_search").mock(
        return_value=httpx.Response(
            400, json={"error": {"type": "parsing_exception", "reason": "bad query"}}
        )
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == 40000
    assert body["msg"] == "bad query"


async def test_unauthorized_codes(build_app, make_client):
    app = build_app()
    async with make_client(app) as client:
        missing = await client.get("/kestrel/indices/demo")
        wrong = await client.get("/kestrel/indices/demo", headers={"Authorization": "Bearer nope"})
    assert missing.json()["code"] == 40100
    assert wrong.json()["code"] == 40101
