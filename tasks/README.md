# 实现任务总览

本目录把 [SPEC.md](../SPEC.md) 拆成可独立执行、可独立验收的 10 个任务。按编号顺序推进，每个任务结束时仓库都应处于可运行状态。

## 交付目标

一条命令拉起整套服务，9 个接口全部可用，`pytest` 全绿：

```bash
docker compose up -d --build
curl -s localhost:8080/readyz
pytest -q
```

## 里程碑

| 里程碑 | 含任务 | 完成标志 |
| --- | --- | --- |
| M0 地基 | 01、02 | 进程能起，`/healthz` 可用，包络、鉴权、`log_id` 生效 |
| M1 通路 | 03 | 能连上 OpenSearch 并正确映射上游错误 |
| M2 核心 | 04、05 | `_search` 可用，`semantic` 编译正确，上限校验生效 |
| M3 管理面 | 06、07 | 索引生命周期与写入/删除全部可用 |
| M4 交付 | 08、09 | 日志收口，compose 一键启动 |
| M5 验收 | 10 | 测试与 SPEC 第 9 节逐条对齐 |

## 依赖关系

```text
01 ──► 02 ──► 03 ──┬──► 04 ──► 05 ──┐
                   ├──► 06 ──────────┼──► 08 ──► 09 ──► 10
                   └──► 07 ──────────┘
```

- 04（查询构建器）不依赖 03，可并行开发，单测用纯函数。
- 06、07 都依赖 03 的客户端，但彼此独立。
- 10 是收口任务，必须在 09 完成后执行。

## 全局工程约定

- Python 3.12，依赖用 `uv`（`uv sync`）或 `pip install -e '.[dev]'` 均可，锁文件提交进仓库。
- 关键依赖：`fastapi`、`uvicorn[standard]`、`httpx`、`pydantic>=2`、`pydantic-settings`。
- 测试依赖：`pytest`、`pytest-asyncio`、`respx`（拦截 httpx，不依赖真实集群）。
- 代码风格：`ruff check` + `ruff format` 通过；行宽 100。
- 类型：公共函数与路由处理函数标注返回类型，`mypy` 不强制但不得出现明显 `Any` 泛滥。
- 提交粒度：一个任务一次提交，提交信息用 `feat|fix|test|chore: <任务号> <摘要>`。
- 禁止在代码、注释、日志、文档中出现任何第三方系统代号；对外只描述为 OpenSearch 或“上游”。

## 完成定义（每个任务都适用）

1. 任务列出的产物全部存在且内容完整。
2. 任务列出的验收项逐条手工验过，结果记录在 PR 描述或提交信息里。
3. `ruff check .` 与 `pytest -q` 在提交时为绿。
4. 不引入 SPEC 第 8 节列出的非目标能力。

## 任务索引

| 编号 | 任务 | 主要产物 |
| --- | --- | --- |
| [01](./01-scaffold.md) | 仓库骨架与技术栈 | `pyproject.toml`、`app/main.py`、`/healthz` |
| [02](./02-config-auth-envelope.md) | 配置、鉴权、包络与日志基建 | `config.py`、`auth.py`、`envelope.py`、`logging.py` |
| [03](./03-opensearch-client.md) | OpenSearch 客户端与错误映射 | `clients/opensearch.py` |
| [04](./04-query-builder.md) | 查询构建器 | `services/query_builder.py` |
| [05](./05-search-api.md) | 检索接口 | `routers/indices.py`、`services/search_service.py` |
| [06](./06-index-lifecycle.md) | 索引生命周期 | `services/index_service.py` |
| [07](./07-data-write-delete.md) | 写入与删除 | `services/data_service.py` |
| [08](./08-observability.md) | 可观测性收口 | 中间件、访问日志、`X-Log-Id` |
| [09](./09-containerization.md) | 容器化与 compose | `Dockerfile`、`docker-compose.yml`、`.env.example` |
| [10](./10-tests-acceptance.md) | 测试与验收 | `tests/`、验收记录 |
