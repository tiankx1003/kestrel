# 02 配置、鉴权、包络与日志基建

## 目标

把 SPEC 第 2 节的通用约定落成可复用的基建：配置对象、`Authorization` 校验、统一响应包络、`log_id` 上下文与错误处理。

## 依赖

01。

## 产物

```text
app/config.py
app/auth.py
app/envelope.py
app/logging.py
app/errors.py          # 业务异常类型
tests/test_auth.py     # 仅鉴权与包络的最小用例
```

## 实现要点

### 配置（`config.py`）

- `Settings(BaseSettings)`，`env_prefix=""`，从环境变量读取 SPEC 7.3 的全部键。
- 字段类型与默认值严格对齐 SPEC 7.3；`AUTH_TOKENS` 用逗号分隔字符串，解析成 `frozenset[str]`（用 `field_validator`）。
- 模块级 `get_settings()` 带 `lru_cache`，测试里可 `get_settings.cache_clear()`。
- 启动时打印一次脱敏后的配置摘要（token 只显示个数，密码显示 `***`）。

### 鉴权（`auth.py`）

- FastAPI 依赖 `require_auth`，读取 `Authorization` 头。
- `AUTH_REQUIRED=false` → 直接放行，返回 `None`。
- 缺失或不是 `Bearer ` 前缀（大小写不敏感） → `UnauthorizedError(code=40100)`。
- token 不在 `AUTH_TOKENS` → `UnauthorizedError(code=40101)`。
- 长度恒定比较用 `hmac.compare_digest`，避免时序侧信道。
- 依赖挂载方式：路由级 `dependencies=[Depends(require_auth)]`，健康检查不挂。

### 包络（`envelope.py`）

- `ok(data: dict) -> dict`：`{"code": 0, "msg": "success", "data": data}`。
- `fail(code: int, msg: str, errors: list | None = None) -> dict`：`{"code": code, "msg": msg, "data": {"errors": [...]}}`。
- 两者都要求调用前 `log_id` 已注入，由响应中间件统一补 `data["log_id"]`（见下）。

### 错误（`errors.py`）

- `KestrelError(Exception)`：字段 `http_status`、`code`、`msg`、`errors`。
- 子类：`UnauthorizedError`、`NotFoundError`(40400)、`ConflictError`(40900)、`ValidationError`(42200)、`UnsupportedError`(50100)、`UpstreamError`(50200)、`UpstreamTimeoutError`(50400)。
- 在 `main.py` 注册三个处理器：
  - `RequestValidationError` → 422，把 FastAPI 的错误列表转成 `{loc, msg, type}`；其中 `type == "json_invalid"` 的用例单独映射为 **400 / `code=40000`**（SPEC 2.4）。
  - `KestrelError` → 对应状态码与 code。
  - 兜底 `Exception` → 500，日志记录堆栈，响应不暴露堆栈。

### 日志（`logging.py`）

- `ContextVar[str] log_id_ctx`。
- `new_log_id()`：`uuid4().hex`。
- `JsonFormatter`：单行 JSON，字段 `ts`（UTC，毫秒，ISO8601 带 `Z`）、`level`、`log_id`、`logger`、`msg`、`extra`。
- `configure_logging(level)`：写 stdout，`propagate=False`，幂等。
- 提供 `bind_log_id()` 上下文管理器，供中间件使用。

### 中间件

在 `main.py` 中实现 HTTP 中间件（顺序：`log_id` → 访问日志）：

1. 生成 `log_id`，写入 contextvar 与 `request.state.log_id`。
2. 读取 `Content-Length`，超过 `MAX_BODY_BYTES` 直接返回 422（`code=42200`，`msg` 说明上限），不进入路由。
3. 调下游。
4. 响应头写 `X-Log-Id`；若响应体是 dict 且含 `data`，补 `data["log_id"]`（已存在则不覆盖）。
5. 记录一条访问日志：`method`、`path`、`status`、`duration_ms`、`error_code`。

## 验收

- 无 `Authorization` 且 `AUTH_REQUIRED=true` → 401，`code=40100`，`data.log_id` 存在。
- `Authorization: Bearer wrong` → 401，`code=40101`。
- `Authorization: Bearer dev-token`（`AUTH_TOKENS=dev-token`）→ 通过。
- `AUTH_REQUIRED=false` 时无头请求通过。
- 任意响应都带 `X-Log-Id`，且与响应体 `data.log_id` 一致。
- 请求体非法 JSON → 400，`code=40000`。
- 未捕获异常 → 500，`code=50000`，响应体不含堆栈。
- `pytest tests/test_auth.py` 通过。

## 备注

- 本任务先不接业务路由，用 `/healthz` 与一个临时的 `/__echo`（仅测试用，10 任务前删除，或改为测试内挂载）验证中间件。
- `log_id` 必须是 32 位小写十六进制，测试里用 `re.fullmatch(r"[0-9a-f]{32}", ...)` 断言。
