"""Request context middleware: log_id, access log, optional body capture (SPEC 2.7)."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth import auth_header_ctx
from app.config import Settings
from app.envelope import KestrelJSONResponse, fail
from app.logging import log_event, log_id_ctx, new_log_id

access_logger = logging.getLogger("kestrel.access")
error_logger = logging.getLogger("kestrel.error")

PROBE_PATHS = frozenset({"/healthz", "/readyz"})
BODY_CAPTURE_LIMIT = 4096


def mask_body(payload: Any) -> Any:
    """Redact credentials and collapse vectors before logging."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            lowered = key.lower()
            if lowered == "authorization":
                payload[key] = "Bearer ***"
            elif key == "vector" and isinstance(value, list):
                payload[key] = f"<omitted:{len(value)}>"
            else:
                mask_body(value)
    elif isinstance(payload, list):
        for item in payload:
            mask_body(item)
    return payload


def _body_for_log(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        parsed = json.loads(raw)
    except ValueError:
        text = raw.decode("utf-8", errors="replace")
    else:
        text = json.dumps(mask_body(parsed), ensure_ascii=False)
    if len(text) > BODY_CAPTURE_LIMIT:
        return text[:BODY_CAPTURE_LIMIT] + "…(truncated)"
    return text


class RequestContextMiddleware:
    """Pure ASGI middleware so request bodies can be inspected without consuming them."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        settings = self.settings
        log_id = new_log_id()
        scope.setdefault("state", {})["log_id"] = log_id
        headers = Headers(scope=scope)
        auth_header_ctx.set(headers.get("authorization"))

        started = time.perf_counter()
        token = log_id_ctx.set(log_id)
        captured: dict[str, Any] = {"status": 0, "body": bytearray()}
        request_body = bytearray()
        too_large = self._declared_too_large(headers)

        async def receive_wrapper() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                chunk = message.get("body", b"")
                remaining = settings.max_body_bytes - len(request_body)
                if remaining > 0:
                    request_body.extend(chunk[:remaining])
            return message

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
                MutableHeaders(raw=message["headers"])["X-Log-Id"] = log_id
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                room = BODY_CAPTURE_LIMIT - len(captured["body"])
                if room > 0:
                    captured["body"].extend(chunk[:room])
            await send(message)

        try:
            if too_large:
                response = KestrelJSONResponse(
                    status_code=422,
                    content=fail(42200, f"请求体超过上限 {settings.max_body_bytes} 字节"),
                )
                await response(scope, receive, send_wrapper)
            else:
                await self.app(scope, receive_wrapper, send_wrapper)
        except Exception:
            # Handle in-band so the 500 envelope still carries log_id and X-Log-Id.
            scope["state"]["error_code"] = 50000
            if captured["status"] != 0:
                raise
            error_logger.exception("unhandled error")
            response = KestrelJSONResponse(status_code=500, content=fail(50000, "服务内部错误"))
            await response(scope, receive, send_wrapper)
        finally:
            try:
                self._log_access(scope, started, captured, request_body)
            finally:
                log_id_ctx.reset(token)

    def _declared_too_large(self, headers: Headers) -> bool:
        declared = headers.get("content-length")
        return bool(
            declared and declared.isdigit() and int(declared) > self.settings.max_body_bytes
        )

    def _log_access(
        self,
        scope: Scope,
        started: float,
        captured: dict[str, Any],
        request_body: bytearray,
    ) -> None:
        path = scope.get("path", "")
        status = int(captured["status"] or 500)
        level = logging.INFO
        if status >= 500:
            level = logging.ERROR
        elif status >= 400:
            level = logging.WARNING

        if path in PROBE_PATHS and level != logging.DEBUG:
            return

        state = scope.get("state") or {}
        path_params = scope.get("path_params") or {}
        fields: dict[str, Any] = {
            "method": scope.get("method"),
            "path": path,
            "status": status,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "took": state.get("took"),
            "index": path_params.get("index"),
            "error_code": state.get("error_code", 0),
        }

        if self.settings.log_bodies:
            body_text = _body_for_log(bytes(captured["body"]))
            if body_text:
                fields["response_body"] = body_text
            request_text = _body_for_log(bytes(request_body))
            if request_text:
                fields["request_body"] = request_text

        log_event(access_logger, level, "access", **fields)
