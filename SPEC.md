# Kestrel 服务规格

> 版本：v2（重写版）
> 状态：待实现
> 读者：编码 Agent

## 0. 文档目的与范围

本文档定义 Kestrel 服务的对外契约与实现要求。Kestrel 是 **OpenSearch 的接入层**，负责统一鉴权、参数校验、查询归一化、响应包络与可观测性，自身不持久化任何数据。

### 0.1 相对上一版的变化

| 项 | 处理 |
| --- | --- |
| 后端 | 由远端检索网关改为**直连 OpenSearch**，整套服务可离线自包含运行 |
| 接口命名 | 全部改为 OpenSearch REST 风格（`/kestrel/indices/{index}/_search` 等） |
| 鉴权头 | 只保留标准 `Authorization`，移除组织、区域、租户、用户等自定义头 |
| 响应包络 | 精简为 `{code, msg, data}`，去掉与原 `message` 重复的字段 |
| 请求 DSL | 移除 `v`、`target`、`select`、`group_by`、`having`，改用 OpenSearch 原生参数 |
| 部署 | 固定为 `docker compose` 单命令拉起（OpenSearch + Kestrel） |
| 安全 | 明确拒绝脚本类查询，参数白名单校验 |

### 0.2 术语

- **索引（index）**：OpenSearch 中存储文档的容器，替代旧文档里的“表”概念。
- **字段（field）**：索引 mapping 中的属性。
- **DSL**：本文第 4 节定义的请求体，语法与 OpenSearch Query DSL 保持一致。
- **上游**：本服务唯一的下游依赖，即 OpenSearch 集群。

## 1. 定位与架构

```
┌────────┐   Authorization: Bearer <token>   ┌───────────┐   HTTP/JSON   ┌────────────┐
│ 调用方 │ ────────────────────────────────► │  Kestrel  │ ────────────► │ OpenSearch │
└────────┘                                   └───────────┘               └────────────┘
                                                   │
                                                   └── 结构化日志（stdout，携带 log_id）
```

Kestrel 只做四件事：

1. **鉴权**：校验 `Authorization: Bearer <token>`。
2. **校验**：按模型做字段级校验，拒绝白名单外的参数与脚本类查询。
3. **归一化**：把查询里的便捷写法（`semantic`）展开成合法的 OpenSearch 请求体，补齐默认值与上限。
4. **包络与观测**：统一响应结构，为每个请求生成 `log_id` 并输出结构化日志。

不做的：不做向量化（调用方直接传 `vector`）、不做重排、不做字段别名、不做跨集群路由、不做数据缓存。

## 2. 通用约定

### 2.1 路由前缀

统一为 `/kestrel`。健康检查接口除外（挂在根路径）。

### 2.2 鉴权

鉴权只依赖一个请求头：

| 请求头 | 必需 | 取值 |
| --- | --- | --- |
| `Authorization` | `AUTH_REQUIRED=true` 时必需 | `Bearer <token>` |

规则：

- `AUTH_REQUIRED=false` 时不校验，请求头可省略（仅用于本地调试）。
- 头缺失或不是 `Bearer <token>` 形式 → `401`，`code=40100`。
- token 不在 `AUTH_TOKENS`（逗号分隔）中 → `401`，`code=40101`。
- 本服务**不定义**任何自定义鉴权头，调用方无需传递组织、区域、租户、用户等标识。
- 默认不把 `Authorization` 转发给 OpenSearch（集群由服务端账号访问）。若 OpenSearch 开启安全插件，置 `OPENSEARCH_FORWARD_AUTH=true`，此时原样透传该头。
- `/healthz`、`/readyz` 不鉴权。

### 2.3 统一响应包络

成功：

```json
{
  "code": 0,
  "msg": "success",
  "data": { "log_id": "5f2c9a1e7b6d4c3f8a0b1c2d3e4f5a6b" }
}
```

失败：

```json
{
  "code": 42200,
  "msg": "参数校验失败：size 必须小于等于 1000",
  "data": {
    "log_id": "5f2c9a1e7b6d4c3f8a0b1c2d3e4f5a6b",
    "errors": [
      { "loc": ["size"], "msg": "必须小于等于 1000", "type": "value_error" }
    ]
  }
}
```

约定：

- `code=0` 表示成功；非 0 表示失败，且与 HTTP 状态码语义一致（见 2.4）。
- **`data` 内必须包含 `log_id`**，失败响应也不例外。
- 所有接口同时返回响应头 `X-Log-Id`，值与 `data.log_id` 一致。
- 业务字段一律 snake_case。
- 与 OpenSearch 同义的参数沿用其原名（`query`、`_source`、`sort`、`from`、`size`、`aggs`、`track_total_hits`），不额外改名。

### 2.4 错误码

| HTTP | code | 场景 |
| --- | --- | --- |
| 200 | 0 | 成功 |
| 400 | 40000 | 请求体不是合法 JSON |
| 401 | 40100 | 缺少 `Authorization` 或格式错误 |
| 401 | 40101 | token 无效 |
| 403 | 40300 | token 无权访问该索引（预留） |
| 404 | 40400 | 索引不存在 |
| 409 | 40900 | 索引已存在 |
| 422 | 42200 | 参数校验失败 |
| 429 | 42900 | 上游限流（预留） |
| 500 | 50000 | 未预期异常 |
| 501 | 50100 | 明确不支持的能力（如删除已有字段） |
| 502 | 50200 | OpenSearch 不可达，或返回 5xx |
| 504 | 50400 | OpenSearch 超时 |

错误映射规则：

- 参数问题在本服务内判定，直接返回 422，不请求上游。
- 上游 4xx：保留原 HTTP 状态，`code = 状态码 * 100`，`msg` 取上游 `error.reason` 的首条原因。
- 上游 5xx 或连接失败：本服务返回 502，`code=50200`，`msg` 不包含上游内部堆栈。
- 上游超时：返回 504。

### 2.5 命名与标识

- 索引名：`^[a-z0-9][a-z0-9._-]{0,254}$`，不得含大写字母，不得以 `_`、`-`、`+` 开头；违反 → 422。
- 字段名：`^[A-Za-z_][A-Za-z0-9_.]{0,254}$`，允许点号表示嵌套路径。
- 文档 ID：字符串，长度 1–512。
- 时间：请求与响应中的时间字段一律 RFC 3339。
- 编码：UTF-8。

### 2.6 资源限制

| 配置项 | 默认值 | 含义 |
| --- | --- | --- |
| `DEFAULT_PAGE_SIZE` | 10 | `size` 缺省值 |
| `MAX_PAGE_SIZE` | 1000 | 单次返回条数上限 |
| `MAX_RESULT_WINDOW` | 10000 | `from + size` 上限 |
| `MAX_BULK_DOCS` | 1000 | 单次批量写入文档数上限 |
| `MAX_DELETE_IDS` | 10000 | 单次按 ID 删除条数上限 |
| `MAX_QUERY_DEPTH` | 32 | 查询对象嵌套深度上限 |
| `MAX_BOOL_CLAUSES` | 256 | 单个 `bool` 子句数组长度上限 |
| `MAX_BODY_BYTES` | 10485760 | 请求体大小上限（10 MiB） |

超限一律返回 422，`msg` 说明具体限制。

### 2.7 log_id 与日志

- 每个请求生成一个 32 位小写十六进制 `log_id`（`uuid4().hex`），通过 contextvar 贯穿请求生命周期。
- 返回位置：`data.log_id` + 响应头 `X-Log-Id`。
- 日志格式：单行 JSON，字段固定为

```json
{"ts":"2026-12-08T00:00:00.123Z","level":"INFO","log_id":"...","method":"POST","path":"/kestrel/indices/demo/_search","status":200,"duration_ms":18,"took":5,"index":"demo","error_code":0}
```

- 默认**不记录**请求体与响应体（可能包含大向量和业务数据）。置 `LOG_BODIES=true` 时记录截断到 4 KiB 的 JSON。
- 日志写 stdout，由容器运行时收集；不落文件。

### 2.8 健康检查

| 方法 | 路径 | 行为 |
| --- | --- | --- |
| GET | `/healthz` | 进程存活即返回 `{"status":"ok"}`，不访问上游 |
| GET | `/readyz` | 探测 OpenSearch `GET /_cluster/health`，正常返回 `{"status":"ok","cluster_status":"green\|yellow"}`，异常返回 503 |

两者均不使用统一包络，便于容器探针解析。

## 3. 接口清单

| # | 方法 | 路径 | 对应 OpenSearch | 说明 |
| --- | --- | --- | --- | --- |
| 1 | PUT | `/kestrel/indices/{index}` | `PUT /{index}` | 创建索引 |
| 2 | GET | `/kestrel/indices/{index}` | `GET /{index}` | 查询索引结构 |
| 3 | POST | `/kestrel/indices/{index}/_mapping` | `PUT /{index}/_mapping` | 追加字段 |
| 4 | DELETE | `/kestrel/indices/{index}/_mapping` | 无（返回 501） | 删除字段，见 5.4 |
| 5 | POST | `/kestrel/indices/{index}/_bulk` | `POST /_bulk` | 批量写入文档 |
| 6 | POST | `/kestrel/indices/{index}/_search` | `POST /{index}/_search` | 检索（核心） |
| 7 | POST | `/kestrel/indices/{index}/_delete_by_query` | `POST /{index}/_delete_by_query` | 按条件删除 |
| 8 | POST | `/kestrel/indices/{index}/_delete` | `POST /_bulk`（delete 动作） | 按文档 ID 删除 |
| 9 | DELETE | `/kestrel/indices/{index}` | `DELETE /{index}` | 删除索引 |

接口 9 为新增能力（原方案没有删除索引），其余为原有能力的重命名。

## 4. 检索接口：`POST /kestrel/indices/{index}/_search`

这是核心接口，请求体语法与 OpenSearch Query DSL 对齐，仅新增一个 `semantic` 便捷节点。

### 4.1 顶层字段

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `query` | object | 否 | `{"match_all":{}}` | 查询条件，见 4.2 |
| `_source` | bool / array / object | 否 | `true` | 返回字段，原样透传 |
| `sort` | array | 否 | 空 | 排序，原样透传 |
| `from` | int ≥ 0 | 否 | `0` | 偏移量 |
| `size` | int ≥ 0 | 否 | `DEFAULT_PAGE_SIZE` | 返回条数 |
| `aggs` | object | 否 | 空 | 聚合，原样透传 |
| `track_total_hits` | bool / int | 否 | `10000` | 总数统计 |
| `highlight` | object | 否 | 空 | 高亮，原样透传 |
| `min_score` | number | 否 | 空 | 最小得分 |
| `search_after` | array | 否 | 空 | 游标分页 |
| `timeout` | string | 否 | `30s` | 查询超时，例如 `10s` |
| `explain` | bool | 否 | `false` | 返回打分解释 |
| `debug` | object | 否 | 空 | `{"return_dsl": true}`，回显最终发往上游的请求体 |

规则：

- 未知顶层字段 → 422（模型 `extra="forbid"`）。
- `from + size > MAX_RESULT_WINDOW` → 422。
- `size > MAX_PAGE_SIZE` → 422。
- 同时提供 `search_after` 与 `from>0` → 422（深分页请二选一）。

### 4.2 query 节点白名单

允许的节点类型（每层只能出现其中一种）：

| 节点 | 说明 |
| --- | --- |
| `bool` | `must` / `should` / `must_not` / `filter`，值可为单对象或数组，统一归一化为数组；`minimum_should_match` 仅 > 0 时输出；`boost` 透传 |
| `term` / `terms` | 精确匹配，值原样透传，**不做字符串化** |
| `range` | `gt` / `gte` / `lt` / `lte` / `format` / `time_zone`，值原样透传 |
| `wildcard` | `value` / `case_insensitive` / `boost` |
| `exists` | `{"field": "..."}` |
| `nested` | `path` + `query`（内部可继续使用任意白名单节点，受深度限制） |
| `match` / `match_phrase` | 全文匹配，`query` / `operator` / `analyzer` / `boost` |
| `multi_match` | `fields` / `query` / `type` / `operator` / `boost` |
| `constant_score` | `filter` + `boost`，内部条件原样透传 |
| `knn` | 向量检索，`field` + `vector` + `k`（+ `min_score` / `boost`） |
| `semantic` | 本服务扩展节点，见 4.3 |
| `match_all` / `ids` | 全量匹配 / 按 ID 匹配 |

**禁止**（命中即 422）：

- `script`、`script_score`、`script_fields`、`runtime_mappings` 等一切可执行脚本的参数。
- 不在白名单内的节点类型。

与旧契约不同的三处刻意调整：

1. 值不再强制字符串化——直连 OpenSearch，字段类型由调用方按 mapping 给出，强制转换会破坏数值字段范围查询。
2. `nested` 内部允许 `bool`——上游原生支持，无需人为设限。
3. `multi_match` 不再附带任何向量参数——需要向量能力时用 `semantic`。

### 4.3 `semantic` 节点

把“向量召回 + 可选词面召回”的权重分配收进一个节点，避免调用方手写 `bool.should` 与 `boost`。

请求字段：

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `field` | string | 是 | — | `knn_vector` 字段名；若以 `_embedding` / `_vector` 结尾，出站时去掉后缀 |
| `vector` | array[number] | 是 | — | 查询向量，长度由调用方保证与 mapping 维度一致 |
| `k` | int | 否 | 10 | 近邻数，范围 1–10000 |
| `dense_weight` | number | 否 | 1.0 | 向量支路权重，范围 `[0, 1]` |
| `text_field` | string | 否 | 空 | 同时做词面匹配的字段；提供时必须同时给 `text_query` |
| `text_query` | string | 否 | 空 | 词面查询串，非空 |
| `text_operator` | `and` / `or` | 否 | `or` | 词面匹配的操作符 |
| `boost` | number | 否 | 1.0 | 整个节点对外权重 |

编译规则（`base = boost`，`dw = dense_weight`）：

1. 只给 `vector`（无 `text_field`）：
   `{"knn": {"<field>": {"vector": [...], "k": k, "boost": base}}}`
2. 同时给 `text_field` 且 `0 < dw < 1`：

```json
{
  "bool": {
    "should": [
      {"knn":   {"<field>": {"vector": [...], "k": k, "boost": <base*dw>}}},
      {"match": {"<text_field>": {"query": "<text_query>", "operator": "<op>", "boost": <base*(1-dw)>}}}
    ],
    "minimum_should_match": 1
  }
}
```

3. `dw == 1` 且给了 `text_field`：只输出 `knn` 支路（不生成 `boost=0` 的子句）。
4. `dw == 0` 且给了 `text_field`：只输出 `match` 支路。
5. `dw == 0` 且**没有** `text_field`：没有任何打分来源 → 422。

说明：

- 绝不为任一子句生成 `boost: 0`：零权重在部分检索栈里会直接关闭该支路，是历史缺陷的成因。
- `field` 的后缀裁剪只影响向量字段名，不影响 `text_field`。
- 本服务不做向量化。调用方须自行把文本转成向量后传入 `vector`；需要服务端向量化的场景不在本期范围。

示例：

```json
{
  "query": {
    "bool": {
      "filter": [{"term": {"status": "published"}}],
      "must": [
        {
          "semantic": {
            "field": "abstract_embedding",
            "vector": [0.11, 0.24, 0.73],
            "k": 50,
            "dense_weight": 0.7,
            "text_field": "title",
            "text_query": "登录失败",
            "text_operator": "and"
          }
        }
      ]
    }
  },
  "size": 10
}
```

### 4.4 排序、字段、聚合与分页

- `sort`：数组形式透传，支持 `{"field": "desc"}` 简写与 `{"field": {"order": "desc"}}` 完整写法。
- `_source`：支持 `true` / `false` / `["a","b"]` / `{"includes": [...], "excludes": [...]}`，原样透传。
- `aggs`：OpenSearch 聚合对象原样透传，不做结构改写；不提供“分组字段 + 指标”的简化语法，需要时直接写 `terms` + 子聚合。
- 分页：`from`/`size` 直连上游，不做二次封装；深分页建议用 `search_after`，不保证 `from` 很大时上游性能。

### 4.5 debug

`debug.return_dsl=true` 时，响应 `data` 中额外返回 `request` 字段，内容为最终发往上游的请求体（含补齐的默认值），便于自查。

### 4.6 响应

`data` 为上游响应的直通结果，另加 `log_id`：

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "log_id": "5f2c9a1e7b6d4c3f8a0b1c2d3e4f5a6b",
    "took": 12,
    "timed_out": false,
    "hits": {
      "total": {"value": 42, "relation": "eq"},
      "max_score": 0.83,
      "hits": [
        {"_index": "demo", "_id": "a1", "_score": 0.83, "_source": {"title": "登录失败排查"}}
      ]
    },
    "aggregations": {}
  }
}
```

- `hits.hits[]._source` 原样返回，不解析、不裁剪、不做类型转换。
- `aggregations` 仅当请求带 `aggs` 时存在。
- `request` 仅当 `debug.return_dsl=true` 时存在。

## 5. 索引管理

### 5.1 创建索引：`PUT /kestrel/indices/{index}`

请求体：

```json
{
  "fields": [
    {"name": "case_id",     "type": "keyword"},
    {"name": "tenant_id",   "type": "long"},
    {"name": "title",       "type": "text", "with_keyword_subfield": true},
    {"name": "published_at","type": "date", "format": "strict_date_optional_time"},
    {"name": "abstract",    "type": "vector", "dimension": 1024, "space_type": "cosinesimil"}
  ],
  "settings": {"number_of_replicas": 0}
}
```

字段类型映射：

| 入参 `type` | 出站 mapping |
| --- | --- |
| `keyword` | `{"type":"keyword"}` |
| `text` | `{"type":"text"}`；`with_keyword_subfield=true` 时追加 `fields.keyword = {"type":"keyword","ignore_above":256}` |
| `long` / `integer` / `short` / `byte` | 同名基本类型 |
| `double` / `float` | 同名基本类型 |
| `boolean` | `{"type":"boolean"}` |
| `date` / `datetime` / `timestamp` | `{"type":"date"}`，可带 `format` |
| `object` / `nested` | 同名类型 |
| `vector` | `{"type":"knn_vector","dimension":<n>,"method":{"name":<method>,"engine":<engine>,"space_type":<space_type>}}` |

校验：

- `fields` 非空；字段名不得重复；字段名与索引名须符合 2.5 的正则。
- `vector` 类型必须给 `dimension`，范围 1–4096；`space_type` 取值 `l2` / `cosinesimil` / `innerproduct`，默认 `cosinesimil`；`method` 默认 `hnsw`，`engine` 默认 `lucene`。
- `settings` 仅允许 `number_of_shards`、`number_of_replicas`、`refresh_interval`、`knn`，其余键 → 422。
- 索引已存在 → 409。

出站请求：

```json
{
  "settings": {"number_of_shards": 1, "number_of_replicas": 0, "knn": true},
  "mappings": {"properties": { "...": {} }}
}
```

`knn: true` 在存在 `vector` 字段时自动开启。

响应：

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "log_id": "...",
    "index": "demo",
    "acknowledged": true,
    "shards_acknowledged": true,
    "field_count": 5,
    "vector_fields": ["abstract"]
  }
}
```

### 5.2 查询索引：`GET /kestrel/indices/{index}`

无请求体。响应：

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "log_id": "...",
    "index": "demo",
    "storage_type": "OPENSEARCH",
    "field_types": [
      {"name": "case_id", "type": "keyword"},
      {"name": "abstract", "type": "knn_vector", "dimension": 1024}
    ],
    "vector_fields": ["abstract"],
    "settings": {"number_of_shards": "1", "number_of_replicas": "0"},
    "mappings": {"properties": {}}
  }
}
```

- `field_types` 由 mapping 推导，`knn_vector` 带 `dimension`。
- `mappings` 保留上游原始结构。
- 索引不存在 → 404。

### 5.3 追加字段：`POST /kestrel/indices/{index}/_mapping`

请求体与 5.1 的 `fields` 相同（不含 `settings`）：

```json
{"fields": [{"name": "new_field", "type": "keyword"}]}
```

校验：

- 字段名重复 → 422。
- 字段已存在于当前 mapping → 422，`msg` 列出冲突字段名。
- 类型变更（同名不同类型）→ 422。

出站：`PUT /{index}/_mapping`，body 为 `{"properties": {...}}`。

响应：

```json
{
  "code": 0,
  "msg": "success",
  "data": {"log_id": "...", "index": "demo", "acknowledged": true, "added_fields": ["new_field"]}
}
```

### 5.4 删除字段：`DELETE /kestrel/indices/{index}/_mapping`

**OpenSearch 不支持从 mapping 中删除已存在的字段**，任何声称支持的实现都只能靠重建索引。本服务不做隐式重建（会复制全量数据、翻倍占用空间、需停机切流），因此该接口固定返回：

```json
{
  "code": 50100,
  "msg": "OpenSearch 不支持删除已存在字段；请新建索引并用 _reindex 迁移，迁移完成后切换读路径",
  "data": {"log_id": "...", "index": "demo", "fields": ["old_field"]}
}
```

HTTP 状态 501。请求体为 `{"fields": ["old_field"]}`，用于回显。校验：`fields` 非空且均为已声明字段，否则 422。

替代路径（写入文档，不作为接口实现）：新建索引 → `_reindex`（可用 `_source.excludes` 排除待删字段）→ 校验条数与抽样 → 切换别名或改调用方配置 → 删除旧索引。

### 5.5 删除索引：`DELETE /kestrel/indices/{index}`

无请求体。响应：

```json
{"code": 0, "msg": "success", "data": {"log_id": "...", "index": "demo", "acknowledged": true}}
```

索引不存在 → 404。

## 6. 写入与删除

### 6.1 批量写入：`POST /kestrel/indices/{index}/_bulk`

请求体：

```json
{
  "docs": [
    {"case_id": "c1", "tenant_id": 1, "title": "登录失败"},
    {"case_id": "c2", "tenant_id": 2, "title": "费用规则"}
  ],
  "id_field": "case_id",
  "refresh": "false"
}
```

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `docs` | array[object] | 是 | — | 待写入文档，不得为空，条数 ≤ `MAX_BULK_DOCS` |
| `id_field` | string | 否 | 空 | 用该字段值作为文档 `_id`；不传则由 OpenSearch 生成 |
| `refresh` | bool / `"true"` / `"wait_for"` / `"false"` | 否 | `"false"` | 写入后刷新策略 |

出站：`POST /_bulk`，NDJSON，每行 `{"index":{"_index":"<index>","_id":"<id>"}}` 后跟文档行。

响应：

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "log_id": "...",
    "index": "demo",
    "took": 8,
    "total": 2,
    "inserted": 2,
    "failed": 0,
    "errors": []
  }
}
```

- `errors` 中每项为 `{"position": 1, "id": "c2", "reason": "mapper_parsing_exception: ..."}`。
- 部分失败时仍返回 200，`code=0`，由 `failed`/`errors` 表达；整体失败（上游 4xx/5xx）按 2.4 映射。

### 6.2 按条件删除：`POST /kestrel/indices/{index}/_delete_by_query`

请求体：

```json
{
  "query": {"bool": {"filter": [{"term": {"tenant_id": 1}}]}},
  "refresh": true,
  "conflicts": "abort",
  "max_docs": null
}
```

- `query` 必填，使用 4.2 的白名单校验（`script` 类同样禁止）。
- `conflicts` 取值 `abort` / `proceed`，默认 `abort`。
- `max_docs` 为空表示不限制，否则须为正整数。

响应：

```json
{
  "code": 0,
  "msg": "success",
  "data": {"log_id": "...", "index": "demo", "took": 23, "deleted": 12, "version_conflicts": 0, "failures": []}
}
```

### 6.3 按 ID 删除：`POST /kestrel/indices/{index}/_delete`

请求体：

```json
{"ids": ["c1", "c2"], "refresh": true}
```

- `ids` 非空、去重后 ≤ `MAX_DELETE_IDS`，元素为非空字符串。
- 出站：`POST /_bulk`，每个 ID 一条 `{"delete":{"_index":"<index>","_id":"<id>"}}`。

响应：

```json
{
  "code": 0,
  "msg": "success",
  "data": {
    "log_id": "...",
    "index": "demo",
    "requested": 2,
    "deleted": 2,
    "not_found": 0,
    "errors": []
  }
}
```

- `not_found` 统计上游返回 `result: not_found` 的条数；`requested` 为去重后的请求数。

## 7. 部署

### 7.1 目录结构

```text
kestrel/
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI 实例、中间件、异常处理、健康检查
│   ├── config.py                # pydantic-settings 配置
│   ├── envelope.py              # 统一响应与错误码
│   ├── logging.py               # log_id 上下文与结构化日志
│   ├── auth.py                  # Authorization 依赖
│   ├── routers/
│   │   └── indices.py           # 9 个业务路由
│   ├── models/
│   │   ├── common.py            # 索引名、字段名等公共校验
│   │   ├── index.py             # 索引与映射模型
│   │   ├── bulk.py              # 写入与删除模型
│   │   └── search.py            # 检索模型与查询节点
│   ├── services/
│   │   ├── index_service.py
│   │   ├── data_service.py
│   │   ├── search_service.py
│   │   └── query_builder.py     # DSL 归一化与 semantic 展开
│   └── clients/
│       └── opensearch.py        # httpx 异步客户端
├── tests/
│   ├── conftest.py
│   ├── test_query_builder.py
│   ├── test_search_api.py
│   ├── test_index_api.py
│   ├── test_data_api.py
│   └── test_auth.py
├── Dockerfile
├── docker-compose.yml
├── .dockerignore
├── .env.example
├── pyproject.toml
├── README.md
├── SPEC.md
└── tasks/
```

### 7.2 compose 拓扑

```yaml
services:
  opensearch:
    image: opensearchproject/opensearch:2.19.1
    environment:
      - discovery.type=single-node
      - DISABLE_SECURITY_PLUGIN=true
      - OPENSEARCH_JAVA_OPTS=-Xms512m -Xmx512m
    volumes:
      - opensearch-data:/usr/share/opensearch/data
    ports: ["9200:9200"]
    healthcheck:
      test: ["CMD-SHELL", "curl -sf http://localhost:9200/_cluster/health || exit 1"]

  kestrel:
    build: .
    ports: ["8080:8080"]
    environment:
      OPENSEARCH_URL: http://opensearch:9200
      AUTH_REQUIRED: "true"
      AUTH_TOKENS: dev-token
    depends_on:
      opensearch:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz')"]

volumes:
  opensearch-data:
```

要求：

- `docker compose up -d --build` 一条命令即可从零启动，无需手工建索引。
- Kestrel 在 OpenSearch 健康后才启动（`depends_on: condition: service_healthy`）。
- Kestrel 镜像内以非 root 用户运行，`HEALTHCHECK` 与 compose 探针一致。
- 不需要 Dashboards；如需调试可在 `profiles: [debug]` 下保留。

### 7.3 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `APP_NAME` | `kestrel` | 服务名，出现在日志与 OpenAPI 标题 |
| `LOG_LEVEL` | `INFO` | 日志级别 |
| `LOG_BODIES` | `false` | 是否记录请求/响应体（截断 4 KiB） |
| `OPENSEARCH_URL` | `http://localhost:9200` | 上游地址 |
| `OPENSEARCH_USERNAME` / `OPENSEARCH_PASSWORD` | 空 | 上游基础认证，二选一或同时为空 |
| `OPENSEARCH_VERIFY_CERTS` | `false` | 是否校验上游证书 |
| `OPENSEARCH_TIMEOUT_SECONDS` | `30` | 上游请求超时 |
| `OPENSEARCH_FORWARD_AUTH` | `false` | 是否把 `Authorization` 透传给上游 |
| `AUTH_REQUIRED` | `true` | 是否校验 token |
| `AUTH_TOKENS` | 空 | 逗号分隔的合法 token 列表 |
| `DEFAULT_PAGE_SIZE` | `10` | 默认返回条数 |
| `MAX_PAGE_SIZE` | `1000` | 单次条数上限 |
| `MAX_RESULT_WINDOW` | `10000` | `from + size` 上限 |
| `MAX_BULK_DOCS` | `1000` | 单次批量写入上限 |
| `MAX_DELETE_IDS` | `10000` | 单次按 ID 删除上限 |
| `MAX_QUERY_DEPTH` | `32` | 查询嵌套深度上限 |
| `MAX_BOOL_CLAUSES` | `256` | 单个 bool 数组长度上限 |
| `MAX_BODY_BYTES` | `10485760` | 请求体大小上限 |

### 7.4 冒烟验证

```bash
docker compose up -d --build
curl -s localhost:8080/readyz

TOKEN='Authorization: Bearer dev-token'

curl -s -X PUT localhost:8080/kestrel/indices/demo -H "$TOKEN" -H 'Content-Type: application/json' -d '{
  "fields": [
    {"name": "case_id", "type": "keyword"},
    {"name": "title", "type": "text"},
    {"name": "embedding", "type": "vector", "dimension": 4}
  ]
}'

curl -s -X POST localhost:8080/kestrel/indices/demo/_bulk -H "$TOKEN" -H 'Content-Type: application/json' -d '{
  "docs": [
    {"case_id": "c1", "title": "登录失败", "embedding": [0.1, 0.2, 0.3, 0.4]},
    {"case_id": "c2", "title": "费用规则", "embedding": [0.2, 0.3, 0.4, 0.5]}
  ],
  "id_field": "case_id",
  "refresh": "true"
}'

curl -s -X POST localhost:8080/kestrel/indices/demo/_search -H "$TOKEN" -H 'Content-Type: application/json' -d '{
  "query": {"bool": {"filter": [{"term": {"case_id": "c1"}}]}},
  "size": 5
}'
```

三次响应都应包含 `log_id`，最后一条应返回 `hits.hits[0]._source.title == "登录失败"`。

## 8. 非目标与边界

- 不做向量化：`vector` 必须由调用方给出，服务端不调用任何模型。
- 不做重排、不做别名映射、不做字段级权限。
- 不支持 `script` 系列参数（安全边界，刻意拒绝）。
- 不支持删除已有字段（见 5.4），不隐式重建索引。
- 不提供 `select` / `group_by` / `having` 简化语法，直接用 `_source` 与 `aggs`。
- 不做多租户隔离、不做组织/区域路由（鉴权只有 `Authorization`）。
- 不做响应体二次解析：`_source` 原样返回。
- 不做跨索引查询（`_search` 固定绑定路径中的 `{index}`）。
- 不在服务端做批量分批重试；超过 `MAX_BULK_DOCS` 的请求直接拒绝。

## 9. 验收标准

1. `docker compose up -d --build` 后，`/readyz` 在 90 秒内返回 `status=ok`。
2. 9 个业务接口全部出现在 `/docs`，且路径与第 3 节一致。
3. 所有成功响应 `code=0` 且 `data.log_id` 为 32 位小写十六进制；失败响应同样带 `log_id`。
4. 缺失 `Authorization` 时返回 401；token 错误返回 401；正确 token 通过。
5. 检索接口：
   - 第 4.3 节的三种 `semantic` 编译结果与规则一致，且不出现 `boost: 0`。
   - `from+size` 超限返回 422。
   - 请求中含 `script` 返回 422。
   - `debug.return_dsl=true` 时 `data.request` 与发往上游的请求体一致。
6. 索引接口：重复字段名、未声明类型、维度越界均返回 422；索引已存在返回 409；不存在返回 404。
7. 数据接口：`docs` 为空、`ids` 为空、`ids` 超过上限均返回 422。
8. `DELETE /_mapping` 固定返回 501，`msg` 包含替代方案提示。
9. `pytest` 全绿，覆盖第 9 节前 8 条中的每一条断言。
10. 冒烟脚本（7.4）可原样执行通过。

## 附录 A 字段对照

| 本服务 | OpenSearch 参数 | 备注 |
| --- | --- | --- |
| `query` | `query` | 白名单节点 + `semantic` 扩展 |
| `_source` | `_source` | 原样透传 |
| `sort` | `sort` | 原样透传 |
| `from` / `size` | `from` / `size` | 加默认值与上限 |
| `aggs` | `aggs` | 原样透传 |
| `track_total_hits` | `track_total_hits` | 默认 10000 |
| `highlight` / `min_score` / `search_after` / `timeout` / `explain` | 同名 | 原样透传 |
| `debug.return_dsl` | 无 | 仅回显，不发给上游 |

## 附录 B 最小可用请求

```json
{
  "query": {"match_all": {}},
  "size": 10
}
```

```bash
curl -s -X POST localhost:8080/kestrel/indices/demo/_search \
  -H 'Authorization: Bearer dev-token' \
  -H 'Content-Type: application/json' \
  -d '{"query":{"match_all":{}},"size":10}'
```
