"""Access log, log_id propagation and body capture (SPEC 2.7, task 08)."""

from __future__ import annotations

import logging

import httpx
import pytest
import respx

OS = "http://os.test"
SEARCH_URL = f"{OS}/demo/_search"
AUTH = {"Authorization": "Bearer dev-token"}


@pytest.fixture
def app(build_app):
    return build_app(OPENSEARCH_URL=OS)


def access_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "kestrel.access"]


def fields_of(record: logging.LogRecord) -> dict:
    return getattr(record, "extra_fields", {})


@respx.mock
async def test_successful_search_emits_one_access_log(app, make_client, caplog):
    caplog.set_level(logging.INFO, logger="kestrel.access")
    respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(
            200, json={"took": 12, "timed_out": False, "hits": {"hits": []}}
        )
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    records = access_records(caplog)
    assert len(records) == 1
    fields = fields_of(records[0])
    assert fields["method"] == "POST"
    assert fields["path"] == "/kestrel/indices/demo/_search"
    assert fields["status"] == 200
    assert fields["index"] == "demo"
    assert fields["took"] == 12
    assert fields["error_code"] == 0
    assert isinstance(fields["duration_ms"], float)
    assert response.headers["X-Log-Id"]


@respx.mock
async def test_unauthorized_is_warning_with_code(app, make_client, caplog):
    caplog.set_level(logging.WARNING, logger="kestrel.access")
    async with make_client(app) as client:
        await client.post("/kestrel/indices/demo/_search", json={"query": {"match_all": {}}})
    records = access_records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert fields_of(records[0])["error_code"] == 40100


async def test_unhandled_error_keeps_log_id(app, make_client, caplog):
    caplog.set_level(logging.ERROR)

    @app.get("/__boom")
    async def boom():
        raise RuntimeError("kaboom")

    async with make_client(app) as client:
        response = await client.get("/__boom")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == 50000
    assert body["data"]["log_id"] == response.headers["X-Log-Id"]
    assert any(r.levelno == logging.ERROR for r in caplog.records)


@respx.mock
async def test_bodies_are_logged_and_masked(build_app, make_client, caplog):
    app = build_app(OPENSEARCH_URL=OS, LOG_BODIES="true")
    caplog.set_level(logging.INFO, logger="kestrel.access")
    respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(200, json={"took": 1, "hits": {"hits": []}})
    )
    async with make_client(app) as client:
        await client.post(
            "/kestrel/indices/demo/_search",
            json={"query": {"semantic": {"field": "embedding", "vector": [0.1, 0.2, 0.3]}}},
            headers=AUTH,
        )
    fields = fields_of(access_records(caplog)[0])
    assert "<omitted:3>" in fields["request_body"]
    assert "0.1" not in fields["request_body"]
    assert "response_body" in fields


@respx.mock
async def test_bodies_are_not_logged_by_default(app, make_client, caplog):
    caplog.set_level(logging.INFO, logger="kestrel.access")
    respx.post(SEARCH_URL).mock(return_value=httpx.Response(200, json={"took": 1, "hits": {}}))
    async with make_client(app) as client:
        await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    fields = fields_of(access_records(caplog)[0])
    assert "request_body" not in fields
    assert "response_body" not in fields


async def test_probes_are_not_logged(app, make_client, caplog):
    caplog.set_level(logging.INFO, logger="kestrel.access")
    async with make_client(app) as client:
        await client.get("/healthz")
        await client.get("/healthz")
    assert access_records(caplog) == []


@respx.mock
async def test_opaque_id_matches_response_log_id(app, make_client):
    route = respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(200, json={"took": 1, "hits": {}})
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search", json={"query": {"match_all": {}}}, headers=AUTH
        )
    log_id = response.json()["data"]["log_id"]
    assert route.calls.last.request.headers["x-opaque-id"] == log_id
