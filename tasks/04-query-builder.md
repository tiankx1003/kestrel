# 04 查询构建器

## 目标

实现 `app/services/query_builder.py`：把检索请求体归一化成可直接发往 OpenSearch 的结构，包含 `semantic` 展开、`bool` 数组归一化、白名单与上限校验。**纯函数、无 IO**，是测试覆盖的重点。

## 依赖

01（模型层可用 02 的错误类型）。

## 产物

```text
app/models/search.py        # Pydantic 请求模型
app/services/query_builder.py
tests/test_query_builder.py
```

## 实现要点

### 请求模型（`models/search.py`）

- `SearchRequest`：字段严格对齐 SPEC 4.1，`model_config = ConfigDict(extra="forbid")`。
- `query` 用 `dict[str, Any]` 接收，交给构建器做逐层校验（Pydantic 无法表达“每层只能出现一种节点”）。
- `size` 用 `conint(ge=0)`、`from_` 通过别名映射到 `from`（`Field(alias="from")`，同时 `populate_by_name=True`）。
- `debug` 为 `DebugOptions(return_dsl: bool = False)`，同样 `extra="forbid"`。

### 构建器主流程

```python
def build_search_body(index: str, req: SearchRequest, settings) -> BuildResult:
    ...
```

`BuildResult` 包含：

- `body: dict` — 最终发往上游的请求体。
- `index: str` — 校验后的索引名。

步骤：

1. 校验索引名（SPEC 2.5 正则），非法 → `ValidationError`。
2. 处理 `from`/`size`：补默认值；`size > MAX_PAGE_SIZE` → 422；`from + size > MAX_RESULT_WINDOW` → 422；`search_after` 与 `from > 0` 同时出现 → 422。
3. 归一化 `query`（缺省补 `{"match_all": {}}`）。
4. 组装：只把**出现过的**顶层字段写入 body（不写空值），顺序固定为 `query`、`_source`、`sort`、`from`、`size`、`aggs`、`highlight`、`min_score`、`search_after`、`track_total_hits`、`timeout`、`explain`。
5. `track_total_hits` 缺省补 `10000`。

### `query` 归一化

`normalize_query(node, depth) -> dict`：

- `depth > MAX_QUERY_DEPTH` → 422。
- `node` 必须是恰好一个键的 dict，否则 422（`msg` 指明“每层只能有一个查询节点”）。
- 键不在白名单 → 422，`msg` 列出允许的类型。
- 命中禁用键（`script`、`script_score`、`script_fields`、`runtime_mappings`）→ 422，`msg` 固定为“不支持脚本类查询”。
- `bool`：
  - 四个子句键 `must`/`should`/`must_not`/`filter`：单对象 → 包成 `[obj]`；数组 → 逐项递归；每数组长度 ≤ `MAX_BOOL_CLAUSES`。
  - `minimum_should_match`：仅当数值 > 0 时输出，否则丢弃。
  - `boost`：原样保留。
  - 未知键（如 `minimum_number_should_match`）→ 422。
- `term`/`terms`/`range`/`wildcard`/`exists`/`match`/`match_phrase`/`multi_match`/`constant_score`/`knn`/`ids`/`match_all`：键与值的结构做浅校验（类型必须是 dict，`exists` 必须含 `field`，`knn` 必须含 `field` 与 `vector`），内容原样透传，**不做任何类型转换**。
- `nested`：必须含 `path` 与 `query`，内部递归 `normalize_query(query, depth+1)`。
- `semantic`：走 4.3 规则展开，产出普通节点后**再校验一次**（保证展开结果仍在白名单内）。

### `semantic` 展开

输入字段与校验按 SPEC 4.3：

- `field` 必须匹配字段名正则；去掉 `_embedding`/`_vector` 后缀得到出站字段名。
- `vector` 非空，元素为 int/float；长度 < 2 或含非数值 → 422。
- `k` 范围 1–10000，默认 10。
- `dense_weight` 范围 `[0,1]`，默认 1.0。
- `text_field` 与 `text_query` 必须同时出现或同时缺省，否则 422。
- `text_operator` 默认 `or`，只允许 `and`/`or`。
- 输出按 SPEC 4.3 的 5 条规则构造；**任何支路的 `boost` 都不得为 0**：`dw==1` 不输出 `match`，`dw==0` 不输出 `knn`。
- 浮点权重保留 6 位小数（`round(x, 6)`），避免 `1.0-0.7` 产生 `0.30000000000000004`。

### 上限与防御

- 递归函数不得无限展开：非 dict/list 的输入直接 422。
- `aggs` 只做“必须是 dict”与深度 ≤ `MAX_QUERY_DEPTH` 的校验，内容透传。
- `sort` 必须是 list，元素为 str 或单键 dict。
- `_source` 允许 bool / list[str] / dict，其余 422。

## 验收（`tests/test_query_builder.py`）

至少覆盖：

1. 空请求 → `{"query":{"match_all":{}},"from":0,"size":10,"track_total_hits":10000}`。
2. `bool.must` 传单对象被归一化为数组；传数组保持数组。
3. `minimum_should_match: 0` 被丢弃，`1` 被保留。
4. `term` 的数值 `1` **不**被转成 `"1"`（与旧实现的关键差异）。
5. `nested` 内部允许 `bool`，且深度正确递增。
6. `script`/`script_score` 任一出现 → 422。
7. 未知查询类型 → 422。
8. 深度超过 `MAX_QUERY_DEPTH` → 422。
9. `size` 超 `MAX_PAGE_SIZE` → 422；`from+size` 超窗口 → 422；`search_after` + `from>0` → 422。
10. `semantic`：
    - 无 `text_field` → 纯 `knn`，`boost` 等于入参。
    - `dw=0.7` + `text_field` → `bool.should` 两路，`knn.boost≈0.7*base`、`match.boost≈0.3*base`，`minimum_should_match=1`。
    - `dw=1` + `text_field` → 只剩 `knn`，不出现 `boost: 0`。
    - `dw=0` + `text_field` → 只剩 `match`。
    - `dw=0` 且无 `text_field` → 422。
    - `field="summary_embedding"` → 出站键为 `summary`。
    - `k=0` / `k=10001` → 422。

## 备注

- 构建器不得读取环境变量，所有阈值通过参数注入（`Settings` 实例），以便测试用极小值验证边界。
- 不要在这个模块里捕获上游异常——它不产生 IO。
- 输出 dict 的键顺序影响可读性与回显比对，建议用 `dict` 字面量按固定顺序构造，不要依赖集合推导。
