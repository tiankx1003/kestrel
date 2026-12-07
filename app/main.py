"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.auth import auth_header_ctx
from app.clients.opensearch import client_lifespan, get_os_client
from app.config import Settings, get_settings
from app.envelope import KestrelJSONResponse, fail
from app.errors import KestrelError
from app.logging import bind_log_id, configure_logging, log_event, new_log_id
from app.routers.indices import router as indices_router

access_logger = logging.getLogger("kestrel.access")
error_logger = logging.getLogger("kestrel.error")


def register_exception_handlers(application: FastAPI) -> None:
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
        msg = "请求体不是合法 JSON" if status == 400 else "参数校验失败"
        return KestrelJSONResponse(status_code=status, content=fail(code, msg, errors=errors))

    @application.exception_handler(KestrelError)
    async def _kestrel_handler(request: Request, exc: KestrelError) -> KestrelJSONResponse:
        return KestrelJSONResponse(
            status_code=exc.http_status,
            content=fail(exc.code, exc.msg, errors=exc.errors, data=exc.data),
        )

    @application.exception_handler(StarletteHTTPException)
    async def _http_handler(request: Request, exc: StarletteHTTPException) -> KestrelJSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return KestrelJSONResponse(
            status_code=exc.status_code,
            content=fail(exc.status_code * 100, detail),
        )

    @application.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception) -> KestrelJSONResponse:
        error_logger.exception("unhandled error", exc_info=exc)
        return KestrelJSONResponse(status_code=500, content=fail(50000, "服务内部错误"))


def register_middleware(application: FastAPI) -> None:
    @application.middleware("http")
    async def _request_context(request: Request, call_next: Any) -> Response:
        settings = getattr(request.app.state, "settings", None) or get_settings()
        log_id = new_log_id()
        request.state.log_id = log_id
        auth_header_ctx.set(request.headers.get("authorization"))
        started = time.perf_counter()
        with bind_log_id(log_id):
            try:
                declared = request.headers.get("content-length")
                too_large = (
                    declared is not None
                    and declared.isdigit()
                    and int(declared) > settings.max_body_bytes
                )
                if too_large:
                    response: Response = KestrelJSONResponse(
                        status_code=422,
                        content=fail(42200, f"请求体超过上限 {settings.max_body_bytes} 字节"),
                    )
                else:
                    response = await call_next(request)
            except KestrelError as exc:
                response = KestrelJSONResponse(
                    status_code=exc.http_status,
                    content=fail(exc.code, exc.msg, errors=exc.errors, data=exc.data),
                )
            response.headers["X-Log-Id"] = log_id
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            level = logging.ERROR if response.status_code >= 500 else logging.INFO
            if 400 <= response.status_code < 500:
                level = logging.WARNING
            log_event(
                access_logger,
                level,
                "access",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                duration_ms=duration_ms,
            )
        return response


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
    register_middleware(application)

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

    application.include_router(indices_router)

    log_event(
        logging.getLogger("kestrel"),
        logging.INFO,
        "service configured",
        **settings.summary(),
    )
    return application


app = create_app()
