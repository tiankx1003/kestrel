# 06 索引生命周期

## 目标

实现 SPEC 第 5 节的 5 个接口：创建、查询、追加字段、删除字段（501）、删除索引。

## 依赖

02、03。

## 产物

```text
app/models/index.py
app/services/index_service.py
app/routers/indices.py        # 追加 5 个路由
tests/test_index_api.py
```

## 实现要点

### 模型（`models/index.py`）

- `FieldDef`：`name`、`type`（枚举）、`dimension`、`space_type`、`method`、`engine`、`format`、`with_keyword_subfield`。`extra="forbid"`。
- `CreateIndexRequest`：`fields: list[FieldDef]`（非空）、`settings: IndexSettings | None`。
- `AddFieldsRequest`：`fields: list[FieldDef]`（非空）。
- `DeleteFieldsRequest`：`fields: list[str]`（非空）。
- `IndexSettings`：仅 `number_of_shards`、`number_of_replicas`、`refresh_interval`、`knn`，`extra="forbid"`。

### 类型映射（`build_mapping(fields) -> dict`）

按 SPEC 5.1 的表实现：

- `vector` → `knn_vector`，必须带 `dimension`（1–4096），`method` 默认 `{"name":"hnsw","engine":"lucene","space_type":"cosinesimil"}`。
- `text` → `text`，`with_keyword_subfield=true` 时补 `fields.keyword`。
- `date`/`datetime`/`timestamp` → `date`，`format` 透传。
- 其余基本类型同名直出。
- 返回 `(properties, vector_fields)`，`vector_fields` 用于 `knn: true` 与响应回显。

### 校验规则

- 字段名重复 → 422，`msg` 列出重复项。
- `name`/`index` 不符合 SPEC 2.5 正则 → 422。
- `vector` 类型缺 `dimension` → 422；`dimension` 越界 → 422；`space_type` 不在枚举 → 422。
- `settings` 出现未允许的键 → 422（模型层已拦，处理器转成标准错误结构）。
- 重复字段在 `_mapping` 追加时 → 先 `GET /{index}` 取现有 mapping，比较属性名，冲突即 422，**不发出写请求**。

### 各接口

1. **创建** `PUT /kestrel/indices/{index}`
   - 先 `HEAD` 或 `GET` 判断是否存在：存在 → 409（`ConflictError`）。
   - body：`{"settings": {...默认值...}, "mappings": {"properties": ...}}`；有 vector 字段时 `settings.knn=true`。
   - 响应按 SPEC 5.1，`field_count` 为字段数，`vector_fields` 为回显列表。
2. **查询** `GET /kestrel/indices/{index}`
   - `GET /{index}` 后把 `mappings.properties` 展平成 `field_types`（只做浅层，不递归展开对象内部字段），`knn_vector` 带上 `dimension`。
   - `settings` 只挑 `number_of_shards`、`number_of_replicas`、`refresh_interval` 三项。
   - 不存在 → 404。
3. **追加字段** `POST /kestrel/indices/{index}/_mapping`
   - 先读现有 mapping；字段已存在 → 422，`msg` 列出冲突字段名。
   - `PUT /{index}/_mapping`，body `{"properties": {...}}`。
   - 响应含 `added_fields`。
4. **删除字段** `DELETE /kestrel/indices/{index}/_mapping`
   - 校验 `fields` 非空且都在现有 mapping 中，否则 422。
   - 固定抛 `UnsupportedError(50100)`，`msg` 用 SPEC 5.4 的原文，`data` 回显 `index` 与 `fields`。
   - **不得**发起任何重建、reindex、删除数据的操作。
5. **删除索引** `DELETE /kestrel/indices/{index}`
   - 不存在 → 404（先查或直接依赖上游 404 映射）。
   - 响应 `{index, acknowledged}`。

### 响应细节

- 所有响应 `data` 都含 `index` 字段（由中间件补 `log_id`）。
- `acknowledged` 直接取上游布尔值，不臆造。

## 验收

- 创建成功 → 200，`field_count` 与入参一致；上游收到的 body 中 `mappings.properties` 结构正确（用 `respx` 抓取请求体断言）。
- 含 `vector` 字段时上游 body 出现 `settings.knn=true`，且 `knn_vector.dimension` 正确。
- 索引已存在 → 409，`code=40900`，且没有发出 `PUT`（`respx` 断言）。
- 重复字段名 → 422，且没有发出任何上游请求。
- `vector` 缺 `dimension` → 422。
- `GET` 返回 `field_types` 与 `vector_fields`，`storage_type` 为 `OPENSEARCH`。
- 追加已存在字段 → 422，`msg` 含字段名，且没有发出 `_mapping` 写请求。
- `DELETE /_mapping` → 501，`code=50100`，`msg` 含“不支持删除已存在字段”。
- `DELETE /indices/{index}` 成功 → 200；不存在 → 404。
- `pytest tests/test_index_api.py` 通过。

## 备注

- `HEAD /{index}` 在部分代理链路下行为不一致，统一用 `GET /{index}` 判断存在性并捕获 404。
- 创建索引的默认 `settings`：`number_of_shards=1`、`number_of_replicas=0`、`refresh_interval` 不写（沿用集群默认），调用方可覆盖。
