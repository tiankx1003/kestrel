"""Contract checks: every SPEC 9 assertion that can be verified in-process."""

from __future__ import annotations

import re

import httpx
import respx

from app.main import create_app

LOG_ID_RE = re.compile(r"^[0-9a-f]{32}$")

EXPECTED_ROUTES = {
    ("put", "/kestrel/indices/{index}"),
    ("get", "/kestrel/indices/{index}"),
    ("post", "/kestrel/indices/{index}/_mapping"),
    ("delete", "/kestrel/indices/{index}/_mapping"),
    ("post", "/kestrel/indices/{index}/_bulk"),
    ("post", "/kestrel/indices/{index}/_search"),
    ("post", "/kestrel/indices/{index}/_delete_by_query"),
    ("post", "/kestrel/indices/{index}/_delete"),
    ("delete", "/kestrel/indices/{index}"),
}


def test_openapi_exposes_all_nine_business_routes(build_app):
    app = build_app()
    paths = app.openapi()["paths"]
    actual = {(method.lower(), path) for path, operations in paths.items() for method in operations}
    missing = EXPECTED_ROUTES - actual
    assert not missing, f"缺少路由：{sorted(missing)}"
    assert len(EXPECTED_ROUTES) == 9


def test_health_probes_present(build_app):
    app = build_app()
    paths = app.openapi()["paths"]
    assert {"get"} == set(paths["/healthz"])
    assert {"get"} == set(paths["/readyz"])


@respx.mock
async def test_every_success_response_has_log_id(build_app, make_client):
    app = build_app(OPENSEARCH_URL="http://os.test")
    respx.post("http://os.test/demo/_search").mock(
        return_value=httpx.Response(200, json={"took": 1, "hits": {"hits": []}})
    )
    async with make_client(app) as client:
        response = await client.post(
            "/kestrel/indices/demo/_search",
            json={"query": {"match_all": {}}},
            headers={"Authorization": "Bearer dev-token"},
        )
    body = response.json()
    assert body["code"] == 0
    assert LOG_ID_RE.match(body["data"]["log_id"])
    assert response.headers["X-Log-Id"] == body["data"]["log_id"]


def test_application_metadata(build_app):
    app = create_app()
    assert app.title == "Kestrel"
    assert app.version == "2.0.0"
