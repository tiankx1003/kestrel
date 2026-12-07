"""Authentication, envelope and request-context behaviour (SPEC 2.2, 2.3, 2.4, 2.7)."""

from __future__ import annotations

import re

import pytest
from fastapi import Depends
from pydantic import BaseModel

from app.auth import require_auth
from app.envelope import ok

LOG_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class EchoBody(BaseModel):
    name: str


def add_routes(app) -> None:
    @app.get("/__protected")
    async def protected(token: str | None = Depends(require_auth)):
        return ok({"token": token})

    @app.post("/__echo")
    async def echo(body: EchoBody, _: str | None = Depends(require_auth)):
        return ok({"name": body.name})


async def test_missing_authorization(build_app, make_client):
    app = build_app()
    add_routes(app)
    async with make_client(app) as client:
        response = await client.get("/__protected")
    assert response.status_code == 401
    body = response.json()
    assert body["code"] == 40100
    assert LOG_ID_RE.match(body["data"]["log_id"])


async def test_invalid_token(build_app, make_client):
    app = build_app()
    add_routes(app)
    async with make_client(app) as client:
        response = await client.get("/__protected", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401
    assert response.json()["code"] == 40101


async def test_bad_scheme_is_rejected(build_app, make_client):
    app = build_app()
    add_routes(app)
    async with make_client(app) as client:
        response = await client.get("/__protected", headers={"Authorization": "dev-token"})
    assert response.status_code == 401
    assert response.json()["code"] == 40100


async def test_valid_token_and_log_id(build_app, make_client):
    app = build_app()
    add_routes(app)
    async with make_client(app) as client:
        response = await client.get("/__protected", headers={"Authorization": "Bearer dev-token"})
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    assert body["msg"] == "success"
    log_id = body["data"]["log_id"]
    assert LOG_ID_RE.match(log_id)
    assert response.headers["X-Log-Id"] == log_id


async def test_auth_disabled(build_app, make_client):
    app = build_app(AUTH_REQUIRED="false")
    add_routes(app)
    async with make_client(app) as client:
        response = await client.get("/__protected")
    assert response.status_code == 200
    assert response.json()["data"]["log_id"]


async def test_healthz_is_not_enveloped(build_app, make_client):
    app = build_app()
    async with make_client(app) as client:
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert LOG_ID_RE.match(response.headers["X-Log-Id"])


async def test_invalid_json_returns_400(build_app, make_client):
    app = build_app()
    add_routes(app)
    async with make_client(app) as client:
        response = await client.post(
            "/__echo",
            content=b"{not json",
            headers={
                "Authorization": "Bearer dev-token",
                "Content-Type": "application/json",
            },
        )
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == 40000
    assert body["data"]["log_id"]


async def test_validation_error_returns_422(build_app, make_client):
    app = build_app()
    add_routes(app)
    async with make_client(app) as client:
        response = await client.post(
            "/__echo",
            json={},
            headers={"Authorization": "Bearer dev-token"},
        )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == 42200
    assert body["data"]["errors"][0]["loc"] == ["body", "name"]


async def test_unknown_path_returns_enveloped_404(build_app, make_client):
    app = build_app()
    async with make_client(app) as client:
        response = await client.get("/nope")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == 40400
    assert LOG_ID_RE.match(body["data"]["log_id"])


async def test_body_too_large(build_app, make_client):
    app = build_app(MAX_BODY_BYTES="16")
    add_routes(app)
    async with make_client(app) as client:
        response = await client.post(
            "/__echo",
            json={"name": "x" * 64},
            headers={"Authorization": "Bearer dev-token"},
        )
    assert response.status_code == 422
    assert "上限" in response.json()["msg"]


@pytest.mark.parametrize("header", ["Bearer", "Basic abc", "bearer "])
async def test_malformed_headers(build_app, make_client, header):
    app = build_app()
    add_routes(app)
    async with make_client(app) as client:
        response = await client.get("/__protected", headers={"Authorization": header})
    assert response.status_code == 401
