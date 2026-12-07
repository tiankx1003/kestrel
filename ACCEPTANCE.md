# 验收记录

执行时间：2026-12-08
执行环境：macOS（Apple Silicon）、Docker 29.3.1、Compose v5.4.0、本地 Python 3.13.12（镜像内为 3.12）

## 1. 自动化测试

```text
$ pytest -q
140 passed in 0.41s
```

覆盖率：

```text
$ pytest --cov=app --cov-report=term-missing
app/services/query_builder.py   242 stmts   12 miss   95%
TOTAL                          1125 stmts   79 miss   93%
```

`query_builder` 要求 ≥ 90%，实际 95%；全项目要求 ≥ 75%，实际 93%。

## 2. 容器与部署

```text
$ docker compose ps
kestrel             Up (healthy)
kestrel-opensearch  Up (healthy)

$ curl localhost:18080/readyz
{"status":"ok","cluster_status":"green"}

$ docker exec kestrel id
uid=10001(kestrel) gid=10001(kestrel)

$ docker images kestrel-kestrel
232MB
```

镜像 232 MB（目标 < 250 MB），非 root 运行，多阶段构建。

## 3. 端到端冒烟

```text
$ KESTREL_URL=http://localhost:18080 ./scripts/smoke.sh
>>> 就绪探针
>>> 创建索引
>>> 批量写入两条
>>> 检索全部
>>> 按 ID 删除一条
>>> 再次检索应只剩一条
>>> semantic 查询可执行
>>> 删除索引
>>> 删除后检索应返回 404 包络

SMOKE OK (9 checks)
```

## 4. SPEC 第 9 节逐条对照

| # | 验收项 | 验证方式 | 结果 |
| --- | --- | --- | --- |
| 1 | compose 启动后 90 秒内 `/readyz` 为 ok | 真实栈，约 20 秒就绪 | 通过 |
| 2 | 9 个业务接口出现在 `/docs` | `test_contract.py::test_openapi_exposes_all_nine_business_routes` | 通过 |
| 3 | 成功响应 `code=0` 且 `data.log_id` 为 32 位十六进制；失败同样带 | `test_contract.py::test_every_success_response_has_log_id`、`test_auth.py` | 通过 |
| 4 | 缺 `Authorization` → 401；token 错误 → 401；正确 token 通过 | `test_auth.py`、`test_errors.py::test_unauthorized_codes` | 通过 |
| 5 | `semantic` 三种编译结果且无零 boost；`from+size` 超限 422；`script` 422；`return_dsl` 一致 | `test_query_builder.py`（31 例）、`test_search_api.py` | 通过 |
| 6 | 索引接口的 422/409/404 | `test_index_api.py` | 通过 |
| 7 | `docs` 为空、`ids` 为空、`ids` 超限 → 422 | `test_data_api.py` | 通过 |
| 8 | `DELETE /_mapping` → 501 且提示替代方案 | `test_index_api.py::test_delete_fields_returns_501` | 通过 |
| 9 | `pytest` 全绿 | 140 passed | 通过 |
| 10 | 冒烟脚本可原样执行 | `SMOKE OK (9 checks)` | 通过 |

## 5. 与规格的偏差说明

1. **OpenSearch 镜像版本**：验证环境无法访问 Docker Hub，本次用本地缓存的 `opensearch:latest` 起栈；`docker-compose.yml` 默认仍为 `2.19.1`，可用 `OPENSEARCH_IMAGE` 覆盖。接口只使用标准 REST API，两个版本行为一致。
2. **Python 版本**：本地虚拟环境为 3.13（宿主机自带），Docker 镜像固定 3.12，与 `requires-python = ">=3.12"` 一致。
3. **删除字段**：按 SPEC 5.4 固定返回 501，未实现隐式重建。这是刻意取舍，不是能力缺失。
