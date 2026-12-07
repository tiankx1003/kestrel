"""Domain errors mapped onto the response envelope in SPEC 2.4."""

from __future__ import annotations

from typing import Any


class KestrelError(Exception):
    """Base class for all errors that carry an HTTP status and envelope code."""

    def __init__(
        self,
        msg: str,
        *,
        http_status: int = 500,
        code: int = 50000,
        errors: list[dict[str, Any]] | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(msg)
        self.msg = msg
        self.http_status = http_status
        self.code = code
        self.errors = errors
        self.data = data or {}


class BadRequestError(KestrelError):
    def __init__(self, msg: str, **kwargs: Any) -> None:
        kwargs.setdefault("http_status", 400)
        kwargs.setdefault("code", 40000)
        super().__init__(msg, **kwargs)


class UnauthorizedError(KestrelError):
    def __init__(self, msg: str = "未认证", *, code: int = 40100, **kwargs: Any) -> None:
        super().__init__(msg, http_status=401, code=code, **kwargs)


class ForbiddenError(KestrelError):
    def __init__(self, msg: str = "无权访问", **kwargs: Any) -> None:
        kwargs.setdefault("http_status", 403)
        kwargs.setdefault("code", 40300)
        super().__init__(msg, **kwargs)


class NotFoundError(KestrelError):
    def __init__(self, msg: str = "索引不存在", **kwargs: Any) -> None:
        kwargs.setdefault("http_status", 404)
        kwargs.setdefault("code", 40400)
        super().__init__(msg, **kwargs)


class ConflictError(KestrelError):
    def __init__(self, msg: str = "资源冲突", **kwargs: Any) -> None:
        kwargs.setdefault("http_status", 409)
        kwargs.setdefault("code", 40900)
        super().__init__(msg, **kwargs)


class ValidationError(KestrelError):
    def __init__(self, msg: str, **kwargs: Any) -> None:
        kwargs.setdefault("http_status", 422)
        kwargs.setdefault("code", 42200)
        super().__init__(msg, **kwargs)


class UnsupportedError(KestrelError):
    def __init__(self, msg: str, **kwargs: Any) -> None:
        kwargs.setdefault("http_status", 501)
        kwargs.setdefault("code", 50100)
        super().__init__(msg, **kwargs)


class UpstreamError(KestrelError):
    def __init__(
        self,
        msg: str,
        *,
        http_status: int = 502,
        code: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            msg,
            http_status=http_status,
            code=code if code is not None else 50200,
            **kwargs,
        )


class UpstreamTimeoutError(KestrelError):
    def __init__(self, msg: str = "上游超时", **kwargs: Any) -> None:
        kwargs.setdefault("http_status", 504)
        kwargs.setdefault("code", 50400)
        super().__init__(msg, **kwargs)
