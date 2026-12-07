# 08 可观测性收口

## 目标

把 SPEC 2.7 的日志规范做完整：访问日志、上游耗时、错误码、可选请求体记录，并确保 `log_id` 贯穿到 OpenSearch 侧。

## 依赖

02、05、06、07。

## 产物

```text
app/logging.py            # 增强
app/middleware.py         # 从 main.py 抽出中间件
app/main.py               # 仅保留装配
tests/test_observability.py
```

## 实现要点

### 访问日志

每个请求一条，字段固定（缺失用 `null`，不要省略键）：

```json
{
  "ts": "2026-12-08T00:00:00.123Z",
  "level": "INFO",
  "log_id": "…",
  "method": "POST",
  "path": "/kestrel/indices/demo/_search",
  "status": 200,
  "duration_ms": 18,
  "took": 5,
  "index": "demo",
  "error_code": 0
}
```

- `index` 从路径参数取（无该参数时为 `null`）。
- `took` 取上游响应体的 `took`（无则为 `null`）。
- `error_code` 取响应包络的 `code`；非包络响应（`/healthz`、`/readyz`）记 `0`。
- 状态码 ≥ 500 用 `ERROR`，4xx 用 `WARNING`，其余 `INFO`。

### 请求体记录

- `LOG_BODIES=false`（默认）时不记录任何请求/响应体。
- 为 `true` 时记录 `request_body` 与 `response_body`，各自序列化后截断到 4096 字符，截断时追加 `"…(truncated)"`。
- 记录前对 `Authorization` 与 `vector` 字段脱敏：`Authorization` 替换为 `"Bearer ***"`，`vector` 数组替换为 `"<omitted:N>"`（N 为长度）。

### 上游关联

- 客户端已在 03 中带 `X-Opaque-Id: <log_id>`，本任务补充断言与文档说明。
- 上游返回错误时，日志额外记 `upstream_status` 与 `upstream_error_type`（不含上游完整响应体）。

### 采样与噪音

- `/healthz`、`/readyz` 不记访问日志（避免探针刷屏），仅在 DEBUG 级别记录。
- 其余请求全量记录，不做采样。

### 启动信息

- 启动时打印一次：版本、监听端口、上游地址（脱敏为 host:port，不含 query）、鉴权开关、各项上限值。

## 验收

- 一次成功检索产生恰好一条访问日志，字段齐全，`log_id` 与响应头一致。
- 401 请求产生一条 `WARNING` 日志，`error_code=40100`。
- 500 请求产生一条 `ERROR` 日志，且日志中有堆栈（响应体中没有）。
- `LOG_BODIES=true` 时日志含 `request_body`，`Authorization` 已脱敏，`vector` 已折叠。
- `LOG_BODIES=false` 时日志不含任何 `*_body` 键。
- 上游请求头含 `X-Opaque-Id`，值等于本次 `log_id`（`respx` 断言）。
- `/healthz` 连续调用 5 次，访问日志条数为 0（或在 DEBUG 级别下为 5）。
- 日志每行是合法 JSON（`json.loads` 全通过）。
- `pytest tests/test_observability.py` 通过。

## 备注

- 不要把 `print` 混进日志；统一走 `logging`。
- 时间戳统一 UTC，格式 `YYYY-MM-DDTHH:MM:SS.mmmZ`。
- 日志字段名一旦确定就不要改，后续接入采集端会依赖这些键。
