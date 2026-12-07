# 05 检索接口

## 目标

落地 `POST /kestrel/indices/{index}/_search`，把 04 的构建器接到 03 的客户端，输出 SPEC 4.6 规定的响应。

## 依赖

02、03、04。

## 产物

```text
app/routers/indices.py          # 本任务先只挂 _search，后续任务追加
app/services/search_service.py
tests/test_search_api.py
```

## 实现要点

### 路由

```python
@router.post("/kestrel/indices/{index}/_search")
async def search(index: str, body: SearchRequest, request: Request): ...
```

- 路径参数 `index` 交给构建器统一校验（不要在路由层重复写正则）。
- 路由级挂 `Depends(require_auth)`。
- 响应使用 `ok(...)` 包络；`log_id` 由中间件补，不要在 service 里重复写。

### service

```python
async def search_documents(index, req, settings, client) -> dict
```

1. `build_search_body`，得到最终 body（内部已做全部校验）。
2. 调 `client.search(index, body)`。
3. 取上游 JSON，抽出 `took`、`timed_out`、`hits`、`aggregations`（存在才放）、`_shards`（可选，默认不透出，避免噪音）。
4. `debug.return_dsl=true` 时追加 `request=body`。
5. 返回 `{**payload, "log_id": ...}`（log_id 由中间件统一补，service 可直接不写）。

注意：上游返回的 `hits.hits[]._source` 必须原样保留，**不做任何结构调整**。

### 响应示例

对齐 SPEC 4.6。`aggregations` 与 `request` 按条件出现，不要输出 `null`。

### 空结果

上游 200 但 `hits.hits == []` → 正常返回 200，`code=0`，`hits.total` 照实输出。

### 索引不存在

上游返回 404 → 由客户端映射为 `NotFoundError(40400)`，路由层统一处理器返回 404。

### 非法索引名

构建器抛 `ValidationError` → 422，`errors[0].loc == ["index"]`。

## 验收

- `respx` 模拟上游 200，响应体 `hits.total.value=2`，接口返回 `code=0` 且 `hits` 与上游逐字段一致。
- `_source` 中的嵌套对象、数组、`null` 原样返回（用含 `{"a":{"b":[1,null]}}` 的样例断言）。
- `debug.return_dsl=true` → `data.request.query` 等于构建器输出，且**未**包含 `debug` 自身。
- 上游 404 → HTTP 404，`code=40400`，`data.log_id` 存在。
- 上游 500 → HTTP 502，`code=50200`。
- 缺 `Authorization` → 401。
- 非法索引名（含大写、含空格）→ 422。
- `size` 超限 → 422，且**没有**向上游发出请求（用 `respx` 断言调用次数为 0）。
- 所有响应 `data.log_id` 匹配 `^[0-9a-f]{32}$`。
- `pytest tests/test_search_api.py` 通过。

## 备注

- 不要在 service 里做 `try/except` 吞异常；统一由 `main.py` 的处理器转换。
- `request` 回显只回显**发往上游的**请求体，不要回显本服务的原始请求（两者在 `semantic` 上有差异，这正是调试价值所在）。
