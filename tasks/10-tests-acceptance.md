# 10 测试与验收

## 目标

把 SPEC 第 9 节的验收标准逐条变成可执行断言，补齐测试缺口，跑通端到端冒烟，并留下验收记录。

## 依赖

01–09。

## 产物

```text
tests/conftest.py
tests/test_query_builder.py      # 04 已建，本任务补齐
tests/test_search_api.py         # 05 已建，本任务补齐
tests/test_index_api.py          # 06 已建，本任务补齐
tests/test_data_api.py           # 07 已建，本任务补齐
tests/test_auth.py               # 02 已建，本任务补齐
tests/test_errors.py             # 新增：错误映射
tests/test_contract.py           # 新增：SPEC 逐条断言
scripts/smoke.sh                 # 端到端冒烟（真实 compose）
ACCEPTANCE.md                    # 验收记录
```

## 实现要点

### 测试基建（`conftest.py`）

- `app` fixture：构造 FastAPI 测试客户端（`httpx.AsyncClient(transport=ASGITransport(app))`），不启真实网络。
- 覆盖配置：`AUTH_TOKENS={"dev-token"}`、`AUTH_REQUIRED=True`、各项上限调到小值（如 `MAX_PAGE_SIZE=50`、`MAX_BULK_DOCS=5`），用 `get_settings.cache_clear()` 生效。
- `respx` 路由：默认注册 `GET /{index}`、`POST /{index}/_search` 等常用桩，各用例按需覆盖。
- `auth_headers` fixture：返回 `{"Authorization": "Bearer dev-token"}`。

### 契约测试（`test_contract.py`）

逐条对应 SPEC 第 9 节：

| # | 断言 |
| --- | --- |
| 1 | `/readyz` 在上游 green 时 200（compose 场景由 smoke.sh 覆盖） |
| 2 | `app.openapi()` 的 paths 包含 SPEC 第 3 节全部 9 条，方法一致 |
| 3 | 每个成功响应 `code=0` 且 `data.log_id` 匹配 `^[0-9a-f]{32}$`；失败响应同样有 `log_id` |
| 4 | 401/401 两种错码；正确 token 通过 |
| 5 | `semantic` 五种编译结果；超限 422；`script` 422；`return_dsl` 一致 |
| 6 | 索引接口的 422/409/404 |
| 7 | `docs` 空、`ids` 空、`ids` 超限 → 422 |
| 8 | `DELETE /_mapping` → 501，`msg` 含替代方案 |
| 9 | 上述断言全部在测试中 |
| 10 | `smoke.sh` 通过 |

### 冒烟脚本（`scripts/smoke.sh`）

- 前置：`docker compose up -d --build` 已执行，`/readyz` 已 ok。
- 步骤：建索引 → 写 2 条 → 检索 1 条 → 按 ID 删 1 条 → 再检索断言只剩 1 条 → 删索引 → 再查断言 404。
- 每步用 `curl -sf`，失败即 `exit 1`；用 `jq -e` 断言关键字段。
- 结束时输出 `SMOKE OK`。
- 脚本不负责启动/停止容器，只做验证（避免污染本地环境）。

### 覆盖率要求

- `query_builder` 行覆盖 ≥ 90%（核心逻辑，必须）。
- 全项目行覆盖 ≥ 75%。
- 用 `pytest --cov=app --cov-report=term-missing`，在 README 中写明命令。

### 验收记录（`ACCEPTANCE.md`）

- 表格：SPEC 第 9 节每一条 → 对应测试名或冒烟步骤 → 结果（通过/不通过）。
- 记录执行环境：Python 版本、OpenSearch 镜像 tag、执行时间。
- 记录 `pytest -q` 与 `smoke.sh` 的原始输出摘要。

## 验收

- `pytest -q` 全绿，输出中无 warning 阻断。
- `pytest --cov=app` 达到覆盖率要求。
- `scripts/smoke.sh` 在干净 compose 环境跑通，输出 `SMOKE OK`。
- `ACCEPTANCE.md` 中 SPEC 第 9 节 10 条全部标记通过，无“待验证”。
- `ruff check .` 与 `ruff format --check .` 通过。
- 仓库无 `TODO`/`FIXME` 遗留（可用 `grep -rn "TODO\\|FIXME" app tests` 自查）。

## 备注

- 不要在测试中连接真实 OpenSearch；真实集群只由 `smoke.sh` 覆盖。
- 断言错误响应时同时断言 HTTP 状态码与 `code`，只断言其一不算通过。
- 若发现 SPEC 与实现不一致，先改 SPEC 再改测试，不要用测试迁就实现。
