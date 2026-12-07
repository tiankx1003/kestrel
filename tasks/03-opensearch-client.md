# 03 OpenSearch 客户端与错误映射

## 目标

实现到 OpenSearch 的 HTTP 客户端，负责连接复用、超时、错误映射，以及 `/readyz` 探测。业务层只面对本客户端的语义，不直接拼 URL。

## 依赖

02。

## 产物

```text
app/clients/opensearch.py
tests/test_client.py
```

## 实现要点

### 客户端

- 基于 `httpx.AsyncClient`，在 FastAPI `lifespan` 中创建与关闭，保存在 `app.state.os_client`。
- 配置：`base_url=OPENSEARCH_URL`、`timeout=OPENSEARCH_TIMEOUT_SECONDS`、`verify=OPENSEARCH_VERIFY_CERTS`。
- 基础认证：`OPENSEARCH_USERNAME`/`OPENSEARCH_PASSWORD` 同时非空时启用。
- 透传鉴权：`OPENSEARCH_FORWARD_AUTH=true` 时，把当前请求的 `Authorization` 原样加到上游请求头（用依赖或 `contextvars` 传递，不要写进全局单例）。
- 固定请求头：`Content-Type: application/json`（`_bulk` 用 `application/x-ndjson`）。
- 默认 `Accept: application/json`。

### 方法集

只暴露业务需要的 8 个方法，全部 `async`、返回 `(status_code, json_body)`：

| 方法 | 上游调用 |
| --- | --- |
| `create_index(index, body)` | `PUT /{index}` |
| `get_index(index)` | `GET /{index}` |
| `put_mapping(index, body)` | `PUT /{index}/_mapping` |
| `delete_index(index)` | `DELETE /{index}` |
| `bulk(ndjson_body, refresh)` | `POST /_bulk` |
| `search(index, body)` | `POST /{index}/_search` |
| `delete_by_query(index, body)` | `POST /{index}/_delete_by_query` |
| `cluster_health()` | `GET /_cluster/health` |

### 错误映射

- `httpx.ConnectError` / `httpx.NetworkError` → `UpstreamError(50200)`，`msg="上游不可达"`。
- `httpx.TimeoutException` → `UpstreamTimeoutError(50400)`。
- 上游返回 4xx：抛 `UpstreamError`，但保留 `http_status` 与上游 code（SPEC 2.4：`code = 状态码 * 100`），`msg` 取 `error.reason` 或 `error.type` 的首条；索引不存在（404 + `index_not_found_exception`）映射成本服务的 `NotFoundError(40400)`。
- 上游返回 5xx：`UpstreamError(50200)`，`msg` 固定为“上游服务错误”，不携带上游原文。
- 响应不是合法 JSON 时按 502 处理并记录 `log_id`。

### 就绪探针

- `GET /readyz` 调 `cluster_health()`：
  - 200 且 `status` ∈ {`green`, `yellow`} → `{"status":"ok","cluster_status":"..."}`。
  - 其他 → 503，`{"status":"degraded"}`，不抛异常。
- 探测超时固定 2 秒，不受业务超时配置影响。

### 连接与超时

- `limits=httpx.Limits(max_connections=100, max_keepalive_connections=20)`。
- 不在客户端内做重试（避免非幂等写入被放大）；重试策略留给调用方。

## 验收

- 用 `respx` 模拟上游，`search` 正常返回 200 时客户端返回原 JSON。
- 模拟 404 + `index_not_found_exception` → 抛 `NotFoundError`，`code=40400`。
- 模拟 500 → 抛 `UpstreamError`，`code=50200`，`msg` 不含上游堆栈。
- 模拟超时 → `UpstreamTimeoutError`，`code=50400`。
- `/readyz` 在上游 green 时 200，在上游不可达时 503。
- `OPENSEARCH_FORWARD_AUTH=true` 时上游能收到同名 `Authorization` 头。
- `pytest tests/test_client.py` 通过。

## 备注

- 客户端不做响应结构校验，只做传输与错误语义；结构校验在各 service 中。
- 所有出站请求都要带 `log_id`（作为 `X-Opaque-Id` 头传给 OpenSearch），便于跨系统排查；缺少该头的测试用例应失败。
