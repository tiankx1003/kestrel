# 09 容器化与 compose 部署

## 目标

把服务打包成镜像，并用一份 `docker-compose.yml` 从零拉起 OpenSearch + Kestrel，满足 SPEC 7.2 的一键启动要求。

## 依赖

01–08 全部完成（应用可运行）。

## 产物

```text
Dockerfile
.dockerignore
docker-compose.yml       # 重写
.env.example             # 补全
README.md
```

## 实现要点

### Dockerfile

- 基础镜像 `python:3.12-slim`，先装依赖再拷代码以复用层缓存。
- 用 `uv` 安装：`COPY pyproject.toml uv.lock ./` → `uv sync --frozen --no-dev`。
- 以非 root 用户运行：`useradd -r -u 10001 kestrel`，`USER 10001`。
- `EXPOSE 8080`，`CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]`。
- 增加 `HEALTHCHECK --interval=15s --timeout=3s --start-period=20s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz')"`。
- 不装编译工具链；`python:3.12-slim` 已能满足 httpx/pydantic 的 wheel 需求。

### .dockerignore

`.git`、`.venv`、`__pycache__`、`*.pyc`、`.pytest_cache`、`.ruff_cache`、`tests`、`docs`、`tasks`、`*.md`（保留 `README.md`）。

### docker-compose.yml

按 SPEC 7.2 重写，要求：

- `opensearch` 服务：固定 `2.19.1` 镜像，单节点、关闭安全插件、512m 堆、命名卷、healthcheck。
- `kestrel` 服务：`build: .`、映射 `8080:8080`、注入 `OPENSEARCH_URL=http://opensearch:9200`、`AUTH_REQUIRED=true`、`AUTH_TOKENS=dev-token`。
- `depends_on` 使用 `condition: service_healthy`。
- 可选：`opensearch-dashboards` 放在 `profiles: ["debug"]` 下，默认不启动。
- 不使用 `version:` 字段（Compose V2 已废弃）。
- 所有服务在同一默认网络内，Kestrel 只能通过服务名访问上游。

### .env.example

按 SPEC 7.3 全量列出，每项带一行注释；敏感项留空。compose 通过 `env_file: .env`（可选）与 `environment` 覆盖并存。

### README.md

必含：

1. 一句话定位与架构图（与 SPEC 第 1 节一致）。
2. 快速开始：`docker compose up -d --build` + 三条 `curl`（建索引、写入、检索），全部带 `Authorization: Bearer dev-token`。
3. 接口清单表（与 SPEC 第 3 节一致）。
4. 鉴权说明：只有一个 `Authorization` 头。
5. 环境变量表（精简版，链到 SPEC）。
6. 本地开发：`uv sync` → `uvicorn app.main:app --reload`。
7. 测试：`pytest -q`。
8. 已知边界：不支持脚本查询、不支持删除已有字段、不做向量化。

## 验收

- `docker compose config` 无错误。
- `docker compose up -d --build` 后 90 秒内两个容器均为 `healthy`。
- `curl -s localhost:8080/readyz` → `{"status":"ok","cluster_status":"..."}`。
- 按 README 的快速开始三条命令原样执行，检索返回刚写入的文档。
- `docker compose down` 后 `docker compose up -d`（不重建）能再次启动，数据卷保留。
- 镜像内进程以 uid 10001 运行（`docker compose exec kestrel id` 验证）。
- 镜像大小 < 250 MB（`docker images` 检查）。
- README 中的命令可直接复制执行，无需额外准备。

## 备注

- 若本机 9200/8080 被占用，compose 中端口改为 `${KESTREL_PORT:-8080}:8080` 与 `${OPENSEARCH_PORT:-9200}:9200`，README 同步说明。
- 不要把 `.env` 提交进仓库；`.env.example` 才是模板。
- 首次启动 OpenSearch 约 20–40 秒，healthcheck 的 `start_period` 要留足。
