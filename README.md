# Kestrel

Kestrel 是 OpenSearch 的接入层：统一鉴权、参数校验、查询归一化、响应包络与可观测性。自带服务、不引入额外存储。

```
┌────────┐   Authorization: Bearer <token>   ┌───────────┐   HTTP/JSON   ┌────────────┐
│ 调用方 │ ────────────────────────────────► │  Kestrel  │ ────────────► │ OpenSearch │
└────────┘                                   └───────────┘               └────────────┘
                                                   │
                                                   └── 结构化日志（stdout，携带 log_id）
```

## 快速开始

```bash
cp .env.example .env       # 可选，按需修改端口与 token
docker compose up -d --build
docker compose ps          # 两个服务都应为 healthy
curl -s localhost:8080/readyz
# {"status":"ok","cluster_status":"green"}
```

### 建索引

```bash
curl -s -X PUT localhost:8080/kestrel/indices/demo \
  -H 'Authorization: Bearer dev-token' \
  -H 'Content-Type: application/json' \
  -d '{
    "fields": [
      {"name": "case_id", "type": "keyword"},
      {"name": "title", "type": "text"},
      {"name": "embedding", "type": "vector", "dimension": 4}
    ]
  }'
```

### 写数据

```bash
curl -s -X POST localhost:8080/kestrel/indices/demo/_bulk \
  -H 'Authorization: Bearer dev-token' \
  -H 'Content-Type: application/json' \
  -d '{
    "docs": [
      {"case_id": "c1", "title": "登录失败", "embedding": [0.1, 0.2, 0.3, 0.4]},
      {"case_id": "c2", "title": "费用规则", "embedding": [0.2, 0.3, 0.4, 0.5]}
    ],
    "id_field": "case_id",
    "refresh": "true"
  }'
```

### 检索

```bash
curl -s -X POST localhost:8080/kestrel/indices/demo/_search \
  -H 'Authorization: Bearer dev-token' \
  -H 'Content-Type: application/json' \
  -d '{
    "query": {
      "bool": {
        "filter": [{"term": {"case_id": "c1"}}]
      }
    },
    "size": 5
  }'
```

响应中的 `data.log_id` 可用于排查；`data.hits` 与 OpenSearch 原生结构一致。

## 接口清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| PUT | `/kestrel/indices/{index}` | 创建索引 |
| GET | `/kestrel/indices/{index}` | 查询索引结构 |
| POST | `/kestrel/indices/{index}/_mapping` | 追加字段 |
| DELETE | `/kestrel/indices/{index}/_mapping` | 删除字段（OpenSearch 不支持，固定 501） |
| POST | `/kestrel/indices/{index}/_bulk` | 批量写入 |
| POST | `/kestrel/indices/{index}/_search` | 检索 |
| POST | `/kestrel/indices/{index}/_delete_by_query` | 按条件删除 |
| POST | `/kestrel/indices/{index}/_delete` | 按 ID 删除 |
| DELETE | `/kestrel/indices/{index}` | 删除索引 |
| GET | `/healthz` | 存活探针 |
| GET | `/readyz` | 就绪探针（探测上游） |

完整契约见 [SPEC.md](SPEC.md)，OpenAPI 文档在 `/docs`。

## 鉴权

只有一个请求头：

```text
Authorization: Bearer <token>
```

`AUTH_REQUIRED=true` 时缺失或非法返回 401；合法 token 由 `AUTH_TOKENS`（逗号分隔）配置。`/healthz`、`/readyz` 不鉴权。

## 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | 日志级别 |
| `LOG_BODIES` | `false` | 是否记录请求/响应体（已脱敏、截断 4KiB） |
| `OPENSEARCH_URL` | `http://localhost:9200` | 上游地址 |
| `OPENSEARCH_USERNAME` / `OPENSEARCH_PASSWORD` | 空 | 上游基础认证 |
| `OPENSEARCH_VERIFY_CERTS` | `false` | 是否校验上游证书 |
| `OPENSEARCH_TIMEOUT_SECONDS` | `30` | 上游超时 |
| `OPENSEARCH_FORWARD_AUTH` | `false` | 是否把 `Authorization` 透传给上游 |
| `AUTH_REQUIRED` | `true` | 是否校验 token |
| `AUTH_TOKENS` | 空 | 逗号分隔的合法 token |
| `MAX_PAGE_SIZE` | `1000` | 单次返回条数上限 |
| `MAX_RESULT_WINDOW` | `10000` | `from + size` 上限 |
| `MAX_BULK_DOCS` | `1000` | 单次批量写入上限 |
| `MAX_DELETE_IDS` | `10000` | 单次按 ID 删除上限 |

完整列表见 [SPEC.md](SPEC.md) 7.3 节。

## 本地开发

```bash
uv venv
uv pip install -e '.[dev]'
uvicorn app.main:app --reload --port 8080
```

需要本地已有 OpenSearch（或先 `docker compose up -d opensearch`）。

## 测试

```bash
pytest -q
pytest --cov=app --cov-report=term-missing
```

单元与接口测试全部基于 `respx` 拦截，不依赖真实集群；端到端验证用 `scripts/smoke.sh`（见任务 10）。

## 已知边界

- 不做向量化：`semantic.vector` 必须由调用方提供。
- 不支持 `script` / `script_score` 等脚本类查询，命中即 422。
- 不支持删除已有字段：OpenSearch 只能重建索引，接口固定返回 501 并给出迁移路径。
- 不做多租户隔离，也没有组织/区域路由，鉴权只有 `Authorization`。
- `_source` 原样返回，不做字段裁剪或类型转换。
