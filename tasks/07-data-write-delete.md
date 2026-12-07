# 07 写入与删除

## 目标

实现 SPEC 第 6 节的 3 个接口：批量写入、按条件删除、按 ID 删除。

## 依赖

02、03（`_delete_by_query` 复用 04 的查询归一化）。

## 产物

```text
app/models/bulk.py
app/services/data_service.py
app/routers/indices.py         # 追加 3 个路由
tests/test_data_api.py
```

## 实现要点

### 批量写入 `POST /kestrel/indices/{index}/_bulk`

模型 `BulkWriteRequest`：

- `docs: list[dict]`，非空，长度 ≤ `MAX_BULK_DOCS`。
- `id_field: str | None`，提供时必须匹配字段名正则。
- `refresh: bool | str`，默认 `"false"`；字符串只允许 `"true"` / `"false"` / `"wait_for"`。

实现：

1. 每条文档校验是 dict 且非空。
2. `id_field` 存在时，从文档取出该字段作为 `_id`：
   - 缺失或为空 → 422，`msg` 指明第几条文档。
   - 同一批 `_id` 重复 → 422（OpenSearch 会后者覆盖前者，属于调用方错误）。
3. 拼 NDJSON：

```text
{"index":{"_index":"demo","_id":"c1"}}
{"case_id":"c1","tenant_id":1}
```

   NDJSON 末尾必须有一个换行；`_bulk` 用 `Content-Type: application/x-ndjson`。
4. 解析上游响应：
   - `took`、`errors[i].index.status`（201/200 为成功，其他为失败）。
   - `inserted` = 成功条数，`failed` = 失败条数。
   - `errors` 数组元素 `{position, id, reason}`，`reason` 取 `error.reason` 或 `error.type`。
5. 部分失败仍是 200 + `code=0`；全部失败也是 200，由 `failed == total` 表达。

### 按条件删除 `POST /kestrel/indices/{index}/_delete_by_query`

模型 `DeleteByQueryRequest`：

- `query: dict`，必填，交给 `normalize_query` 校验（复用 04，禁止脚本）。
- `refresh: bool`，默认 `false`。
- `conflicts: "abort" | "proceed"`，默认 `abort`。
- `max_docs: int | None`，正整数或空。

实现：

- body：`{"query": <归一化结果>, "refresh": ..., "conflicts": ..., "max_docs": ...}`，`max_docs` 为 null 时不写该键。
- 响应：`{took, deleted, version_conflicts, failures}`，`failures` 取上游原数组（截断到 20 条避免响应过大，截断时追加 `"truncated": true`）。

### 按 ID 删除 `POST /kestrel/indices/{index}/_delete`

模型 `DeleteByIdsRequest`：

- `ids: list[str]`，非空、去重后 ≤ `MAX_DELETE_IDS`、元素非空字符串（长度 1–512）。
- `refresh: bool`，默认 `false`。

实现：

- 用 `_bulk` 发 `delete` 动作，NDJSON 每行 `{"delete":{"_index":"<index>","_id":"<id>"}}`。
- 统计：`requested`（去重后数量）、`deleted`（`result=="deleted"`）、`not_found`（`result=="not_found"`）、`errors`（其他情况）。

### 通用

- 三个接口都先校验索引名。
- 索引不存在：写入返回 404（上游 `index_not_found_exception` 映射）；两个删除接口同样映射为 404。
- 空请求体、缺字段由 Pydantic 拦成 422。

## 验收

- `docs` 为空 → 422；超过 `MAX_BULK_DOCS` → 422，且无上游请求。
- `id_field` 指向的字段缺失 → 422，`msg` 含位置（如“第 2 条文档”）。
- 同批重复 `_id` → 422。
- 正常写入：上游收到 NDJSON，行数为 `docs*2`，首行是 `{"index":{...}}`；响应 `inserted` 与成功数一致。
- 上游部分失败（构造一条 `mapper_parsing_exception`）：HTTP 200，`code=0`，`failed=1`，`errors[0].position` 正确。
- `_delete_by_query`：`query` 含 `script` → 422；正常返回 `deleted` 与上游一致；`max_docs` 为 null 时上游 body 无该键。
- `_delete`：`ids` 为空 → 422；含 10001 个（调小配置后测）→ 422；重复 ID 被去重，`requested` 等于去重后数量；上游返回 `not_found` 时计数正确。
- 所有成功响应含 `log_id`。
- `pytest tests/test_data_api.py` 通过。

## 备注

- 不要用 `_delete_by_query` 实现按 ID 删除，也不要循环单条删除——一次 `_bulk` 完成，避免 N 次往返。
- `refresh` 默认关闭：批量写入后由调用方显式 `"refresh":"true"` 或 `POST /{index}/_refresh`（不在本服务暴露）。
- NDJSON 拼接用 `json.dumps(..., ensure_ascii=False)` + `"\n"`，不要手动拼字符串。
