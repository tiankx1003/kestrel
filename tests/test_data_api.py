"""Bulk write and delete endpoints (SPEC 6, task 07)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

OS = "http://os.test"
BULK_URL = f"{OS}/_bulk"
DELETE_QUERY_URL = f"{OS}/demo/_delete_by_query"
AUTH = {"Authorization": "Bearer dev-token"}


@pytest.fixture
def app(build_app):
    return build_app(OPENSEARCH_URL=OS)


def parse_ndjson(raw: bytes) -> list[dict]:
    return [json.loads(line) for line in raw.decode().splitlines() if line]


@respx.mock
async def test_bulk_write_builds_ndjson(app, make_client):
    route = respx.post(BULK_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "took": 5,
                "errors": False,
                "items": [
                    {"index": {"_index": "demo", "_id": "c1", "status": 201}},
                    {"index": {"_index": "demo", "_id": "c2", "status": 201}},
                ],
            },
        )
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_bulk",
            json={
                "docs": [
                    {"case_id": "c1", "title": "a"},
                    {"case_id": "c2", "title": "b"},
                ],
                "id_field": "case_id",
                "refresh": "true",
            },
            headers=AUTH,
        )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["total"] == 2
    assert data["inserted"] == 2
    assert data["failed"] == 0

    lines = parse_ndjson(route.calls.last.request.content)
    assert lines[0] == {"index": {"_index": "demo", "_id": "c1"}}
    assert lines[1] == {"case_id": "c1", "title": "a"}
    assert len(lines) == 4
    assert route.calls.last.request.url.params["refresh"] == "true"
    assert route.calls.last.request.headers["content-type"] == "application/x-ndjson"


@respx.mock
async def test_bulk_partial_failure(app, make_client):
    respx.post(BULK_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "took": 4,
                "errors": True,
                "items": [
                    {"index": {"_index": "demo", "_id": "c1", "status": 201}},
                    {
                        "index": {
                            "_index": "demo",
                            "_id": "c2",
                            "status": 400,
                            "error": {"type": "mapper_parsing_exception", "reason": "bad field"},
                        }
                    },
                ],
            },
        )
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_bulk",
            json={"docs": [{"a": 1}, {"a": "x"}], "id_field": None},
            headers=AUTH,
        )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["inserted"] == 1
    assert data["failed"] == 1
    assert data["errors"][0]["position"] == 1
    assert data["errors"][0]["reason"] == "bad field"


async def test_empty_docs_is_rejected(app, make_client):
    async with make_client(app) as client:
        response = await client.post("/kestrel/indices/demo/_bulk", json={"docs": []}, headers=AUTH)
    assert response.status_code == 422


@respx.mock
async def test_bulk_docs_limit(build_app, make_client):
    app = build_app(OPENSEARCH_URL=OS, MAX_BULK_DOCS="2")
    route = respx.post(BULK_URL)
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_bulk",
            json={"docs": [{"a": 1}, {"a": 2}, {"a": 3}]},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert "不能超过 2" in response.json()["msg"]
    assert route.call_count == 0


@respx.mock
async def test_missing_id_field_reports_position(app, make_client):
    route = respx.post(BULK_URL)
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_bulk",
            json={"docs": [{"case_id": "c1"}, {"title": "no id"}], "id_field": "case_id"},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert "第 2 条" in response.json()["msg"]
    assert route.call_count == 0


@respx.mock
async def test_duplicate_ids_are_rejected(app, make_client):
    route = respx.post(BULK_URL)
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_bulk",
            json={"docs": [{"case_id": "c1"}, {"case_id": "c1"}], "id_field": "case_id"},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert "重复" in response.json()["msg"]
    assert route.call_count == 0


@respx.mock
async def test_delete_by_query(app, make_client):
    route = respx.post(DELETE_QUERY_URL).mock(
        return_value=httpx.Response(
            200, json={"took": 9, "deleted": 3, "version_conflicts": 0, "failures": []}
        )
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_delete_by_query",
            json={"query": {"bool": {"filter": {"term": {"tenant_id": 1}}}}},
            headers=AUTH,
        )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["deleted"] == 3

    sent = json.loads(route.calls.last.request.content)
    assert sent["query"]["bool"]["filter"] == [{"term": {"tenant_id": 1}}]
    assert sent["conflicts"] == "abort"
    assert "refresh" not in sent
    assert "max_docs" not in sent


@respx.mock
async def test_delete_by_query_rejects_script(app, make_client):
    route = respx.post(DELETE_QUERY_URL)
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_delete_by_query",
            json={"query": {"script": {"script": "true"}}},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert "脚本" in response.json()["msg"]
    assert route.call_count == 0


@respx.mock
async def test_delete_by_ids_deduplicates(app, make_client):
    route = respx.post(BULK_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "took": 2,
                "errors": False,
                "items": [
                    {"delete": {"_id": "c1", "result": "deleted", "status": 200}},
                    {"delete": {"_id": "c2", "result": "not_found", "status": 404}},
                ],
            },
        )
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_delete",
            json={"ids": ["c1", "c2", "c1"]},
            headers=AUTH,
        )
    data = response.json()["data"]
    assert data["requested"] == 2
    assert data["deleted"] == 1
    assert data["not_found"] == 1

    lines = parse_ndjson(route.calls.last.request.content)
    assert lines == [
        {"delete": {"_index": "demo", "_id": "c1"}},
        {"delete": {"_index": "demo", "_id": "c2"}},
    ]


async def test_empty_ids_is_rejected(app, make_client):
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_delete", json={"ids": []}, headers=AUTH
        )
    assert response.status_code == 422


@respx.mock
async def test_delete_ids_limit(build_app, make_client):
    app = build_app(OPENSEARCH_URL=OS, MAX_DELETE_IDS="2")
    route = respx.post(BULK_URL)
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_delete", json={"ids": ["a", "b", "c"]}, headers=AUTH
        )
    assert response.status_code == 422
    assert "不能超过 2" in response.json()["msg"]
    assert route.call_count == 0
