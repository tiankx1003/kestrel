"""Structured logging and request-scoped log_id (SPEC 2.7)."""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

log_id_ctx: ContextVar[str] = ContextVar("log_id", default="")

_HANDLER_TAG = "kestrel-json-handler"


def new_log_id() -> str:
    """32 lowercase hex characters."""
    return uuid4().hex


@contextmanager
def bind_log_id(log_id: str) -> Iterator[None]:
    token = log_id_ctx.set(log_id)
    try:
        yield
    finally:
        log_id_ctx.reset(token)


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class JsonFormatter(logging.Formatter):
    """One JSON object per line; extra fields go under the top-level keys."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": utc_now_iso(),
            "level": record.levelname,
            "log_id": log_id_ctx.get(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Idempotent stdout logging setup."""
    root = logging.getLogger()
    root.setLevel(level.upper())
    for handler in list(root.handlers):
        if getattr(handler, "_kestrel_tag", None) == _HANDLER_TAG:
            root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._kestrel_tag = _HANDLER_TAG  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.propagate = False


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_event(
    logger: logging.Logger,
    level: int,
    msg: str,
    **fields: Any,
) -> None:
    """Emit a log line whose extra fields become top-level JSON keys."""
    logger.log(level, msg, extra={"extra_fields": fields})
