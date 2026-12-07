# 01 仓库骨架与技术栈

## 目标

从空仓库搭出可运行的 FastAPI 应用骨架，`uvicorn app.main:app` 能起，`/healthz` 返回 `{"status":"ok"}`。

## 依赖

无（首个任务）。

## 产物

```text
pyproject.toml
app/__init__.py
app/main.py
app/config.py            # 仅最小占位，02 补全
app/routers/__init__.py
app/models/__init__.py
app/services/__init__.py
app/clients/__init__.py
tests/__init__.py
.env.example             # 仅 OPENSEARCH_URL 一项，09 补全
.dockerignore
```

## 实现要点

1. `pyproject.toml`
   - `requires-python = ">=3.12"`
   - 运行时依赖：`fastapi`、`uvicorn[standard]`、`httpx`、`pydantic>=2`、`pydantic-settings`
   - 开发依赖组 `dev`：`pytest`、`pytest-asyncio`、`respx`、`ruff`
   - 配置 `[tool.ruff]`（行宽 100、目标 py312）与 `[tool.pytest.ini_options]`（`asyncio_mode = "auto"`、`testpaths = ["tests"]`）
2. `app/main.py`
   - `FastAPI(title="Kestrel", version="2.0.0")`，`root_path` 留空，路由统一在 `/kestrel` 下挂载（05 开始挂业务路由）。
   - `GET /healthz` 直接返回 `{"status":"ok"}`，**不使用统一包络**、不鉴权。
   - 应用启动/关闭时只做日志打印，不连数据库（客户端生命周期在 03 接入）。
3. 目录只建空包（`__init__.py`），不写业务代码。
4. `.dockerignore` 初版：`.git`、`.venv`、`__pycache__`、`tests`、`*.pyc`、`tasks`、`docs`。

## 验收

- `uv sync`（或 `pip install -e '.[dev]'`）成功。
- `uvicorn app.main:app --port 8080` 启动无报错。
- `curl -s localhost:8080/healthz` → `{"status":"ok"}`。
- `curl -s localhost:8080/docs` 返回 200，页面标题为 Kestrel。
- `ruff check .` 通过。

## 备注

- 不要在本任务引入数据库、缓存、消息队列等任何额外基础设施。
- `/healthz` 必须保持零依赖，后续任务不得给它加鉴权或上游探测（那是 `/readyz` 的职责，在 03 实现）。
