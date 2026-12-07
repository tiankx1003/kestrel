"""Index lifecycle endpoints (SPEC 5, task 06)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

OS = "http://os.test"
INDEX_URL = f"{OS}/demo"
AUTH = {"Authorization": "Bearer dev-token"}

CREATE_BODY = {
    "fields": [
        {"name": "case_id", "type": "keyword"},
        {"name": "title", "type": "text", "with_keyword_subfield": True},
        {"name": "embedding", "type": "vector", "dimension": 4},
    ]
}

INDEX_STATE = {
    "demo": {
        "aliases": {},
        "mappings": {
            "properties": {
                "case_id": {"type": "keyword"},
                "title": {
                    "type": "text",
                    "fields": {"keyword": {"type": "keyword", "ignore_above": 256}},
                },
                "embedding": {"type": "knn_vector", "dimension": 4},
            }
        },
        "settings": {
            "index": {
                "number_of_shards": "1",
                "number_of_replicas": "0",
                "creation_date": "1700000000000",
            }
        },
    }
}


@pytest.fixture
def app(build_app):
    return build_app(OPENSEARCH_URL=OS)


@respx.mock
async def test_create_index_builds_mapping(app, make_client):
    respx.get(INDEX_URL).mock(
        return_value=httpx.Response(
            404, json={"error": {"type": "index_not_found_exception", "reason": "missing"}}
        )
    )
    put = respx.put(INDEX_URL).mock(
        return_value=httpx.Response(200, json={"acknowledged": True, "shards_acknowledged": True})
    )
    async with make_client(app) as client:
        response = await client.put("/kestrel/indices/demo", json=CREATE_BODY, headers=AUTH)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["field_count"] == 3
    assert data["vector_fields"] == ["embedding"]
    assert data["acknowledged"] is True

    sent = json.loads(put.calls.last.request.content)
    props = sent["mappings"]["properties"]
    assert props["case_id"] == {"type": "keyword"}
    assert props["title"]["fields"]["keyword"]["ignore_above"] == 256
    assert props["embedding"] == {
        "type": "knn_vector",
        "dimension": 4,
        "method": {"name": "hnsw", "engine": "lucene", "space_type": "cosinesimil"},
    }
    assert sent["settings"]["knn"] is True
    assert sent["settings"]["number_of_shards"] == 1


@respx.mock
async def test_create_existing_index_conflicts(app, make_client):
    respx.get(INDEX_URL).mock(return_value=httpx.Response(200, json=INDEX_STATE))
    put = respx.put(INDEX_URL)
    async with make_client(app) as client:
        response = await client.put("/kestrel/indices/demo", json=CREATE_BODY, headers=AUTH)
    assert response.status_code == 409
    assert response.json()["code"] == 40900
    assert put.call_count == 0


async def test_duplicate_field_names(app, make_client):
    body = {"fields": [{"name": "a", "type": "keyword"}, {"name": "a", "type": "text"}]}
    async with make_client(app) as client:
        response = await client.put("/kestrel/indices/demo", json=body, headers=AUTH)
    assert response.status_code == 422
    assert "字段名重复" in str(response.json()["data"]["errors"])


async def test_vector_requires_dimension(app, make_client):
    body = {"fields": [{"name": "v", "type": "vector"}]}
    async with make_client(app) as client:
        response = await client.put("/kestrel/indices/demo", json=body, headers=AUTH)
    assert response.status_code == 422
    assert "dimension" in str(response.json()["data"]["errors"])


@respx.mock
async def test_get_index_details(app, make_client):
    respx.get(INDEX_URL).mock(return_value=httpx.Response(200, json=INDEX_STATE))
    async with make_client(app) as client:
        response = await client.get("/kestrel/indices/demo", headers=AUTH)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["storage_type"] == "OPENSEARCH"
    assert data["vector_fields"] == ["embedding"]
    assert {"name": "embedding", "type": "knn_vector", "dimension": 4} in data["field_types"]
    assert data["settings"] == {"number_of_shards": "1", "number_of_replicas": "0"}
    assert data["mappings"]["properties"]["case_id"] == {"type": "keyword"}


@respx.mock
async def test_get_missing_index_returns_404(app, make_client):
    respx.get(INDEX_URL).mock(
        return_value=httpx.Response(
            404, json={"error": {"type": "index_not_found_exception", "reason": "missing"}}
        )
    )
    async with make_client(app) as client:
        response = await client.get("/kestrel/indices/demo", headers=AUTH)
    assert response.status_code == 404
    assert response.json()["code"] == 40400


@respx.mock
async def test_add_fields(app, make_client):
    respx.get(INDEX_URL).mock(return_value=httpx.Response(200, json=INDEX_STATE))
    mapping = respx.put(f"{INDEX_URL}/_mapping").mock(
        return_value=httpx.Response(200, json={"acknowledged": True})
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_mapping",
            json={"fields": [{"name": "status", "type": "keyword"}]},
            headers=AUTH,
        )
    assert response.status_code == 200
    assert response.json()["data"]["added_fields"] == ["status"]
    sent = json.loads(mapping.calls.last.request.content)
    assert sent == {"properties": {"status": {"type": "keyword"}}}


@respx.mock
async def test_add_existing_field_is_rejected_before_write(app, make_client):
    respx.get(INDEX_URL).mock(return_value=httpx.Response(200, json=INDEX_STATE))
    mapping = respx.put(f"{INDEX_URL}/_mapping")
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_mapping",
            json={"fields": [{"name": "case_id", "type": "keyword"}]},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert "case_id" in response.json()["msg"]
    assert mapping.call_count == 0


@respx.mock
async def test_delete_fields_returns_501(app, make_client):
    respx.get(INDEX_URL).mock(return_value=httpx.Response(200, json=INDEX_STATE))
    async with make_client(app) as client:
        response = await client.request(
            "DELETE",
            "/kestrel/indices/demo/_mapping",
            json={"fields": ["title"]},
            headers=AUTH,
        )
    assert response.status_code == 501
    body = response.json()
    assert body["code"] == 50100
    assert "不支持删除已存在字段" in body["msg"]
    assert body["data"]["fields"] == ["title"]
    assert body["data"]["log_id"]


@respx.mock
async def test_delete_unknown_field_is_422(app, make_client):
    respx.get(INDEX_URL).mock(return_value=httpx.Response(200, json=INDEX_STATE))
    async with make_client(app) as client:
        response = await client.request(
            "DELETE",
            "/kestrel/indices/demo/_mapping",
            json={"fields": ["nope"]},
            headers=AUTH,
        )
    assert response.status_code == 422
    assert "字段不存在" in response.json()["msg"]


@respx.mock
async def test_delete_index(app, make_client):
    respx.delete(INDEX_URL).mock(return_value=httpx.Response(200, json={"acknowledged": True}))
    async with make_client(app) as client:
        response = await client.delete("/kestrel/indices/demo", headers=AUTH)
    data = response.json()["data"]
    assert data["index"] == "demo"
    assert data["acknowledged"] is True
    assert data["log_id"]


@respx.mock
async def test_delete_missing_index_returns_404(app, make_client):
    respx.delete(INDEX_URL).mock(
        return_value=httpx.Response(
            404, json={"error": {"type": "index_not_found_exception", "reason": "missing"}}
        )
    )
    async with make_client(app) as client:
        response = await client.delete("/kestrel/indices/demo", headers=AUTH)
    assert response.status_code == 404
