"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.clients.opensearch import client_lifespan, get_os_client
from app.config import Settings, get_settings
from app.envelope import KestrelJSONResponse, fail
from app.errors import KestrelError
from app.logging import configure_logging, log_event
from app.middleware import RequestContextMiddleware
from app.routers.indices import router as indices_router

error_logger = logging.getLogger("kestrel.error")


def register_exception_handlers(application: FastAPI) -> None:
    """Every error becomes an envelope with a log_id and a matching code (SPEC 2.4)."""

    @application.exception_handler(RequestValidationError)
    async def _validation_handler(
        request: Request, exc: RequestValidationError
    ) -> KestrelJSONResponse:
        errors: list[dict[str, Any]] = []
        status, code = 422, 42200
        for item in exc.errors():
            err_type = str(item.get("type", ""))
            if err_type == "json_invalid":
                status, code = 400, 40000
            errors.append(
                {
                    "loc": list(item.get("loc", ())),
                    "msg": str(item.get("msg", "")),
                    "type": err_type,
                }
            )
        request.state.error_code = code
        msg = "请求体不是合法 JSON" if status == 400 else "参数校验失败"
        return KestrelJSONResponse(status_code=status, content=fail(code, msg, errors=errors))

    @application.exception_handler(KestrelError)
    async def _kestrel_handler(request: Request, exc: KestrelError) -> KestrelJSONResponse:
        request.state.error_code = exc.code
        return KestrelJSONResponse(
            status_code=exc.http_status,
            content=fail(exc.code, exc.msg, errors=exc.errors, data=exc.data),
        )

    @application.exception_handler(StarletteHTTPException)
    async def _http_handler(request: Request, exc: StarletteHTTPException) -> KestrelJSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
        code = exc.status_code * 100
        request.state.error_code = code
        return KestrelJSONResponse(status_code=exc.status_code, content=fail(code, detail))

    @application.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception) -> KestrelJSONResponse:
        request.state.error_code = 50000
        error_logger.exception("unhandled error", exc_info=exc)
        return KestrelJSONResponse(status_code=500, content=fail(50000, "服务内部错误"))


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    application = FastAPI(
        title="Kestrel",
        version=__version__,
        default_response_class=KestrelJSONResponse,
        lifespan=client_lifespan,
    )
    application.state.settings = settings
    register_exception_handlers(application)
    application.add_middleware(RequestContextMiddleware, settings=settings)
    application.include_router(indices_router)

    @application.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness probe: process is up, never touches upstream."""
        return {"status": "ok"}

    @application.get("/readyz")
    async def readyz(request: Request) -> Response:
        """Readiness probe: upstream cluster is reachable and usable."""
        try:
            health = await get_os_client(request).cluster_health()
        except KestrelError:
            return Response(
                content='{"status":"degraded"}',
                status_code=503,
                media_type="application/json",
            )
        cluster_status = str(health.get("status", "unknown"))
        if cluster_status in {"green", "yellow"}:
            return KestrelJSONResponse(
                status_code=200,
                content={"status": "ok", "cluster_status": cluster_status},
            )
        return KestrelJSONResponse(
            status_code=503,
            content={"status": "degraded", "cluster_status": cluster_status},
        )

    log_event(
        logging.getLogger("kestrel"),
        logging.INFO,
        "service configured",
        **settings.summary(),
    )
    return application


app = create_app()
