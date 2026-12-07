# Kestrel

OpenSearch 的接入层：统一鉴权、参数校验、响应包络与可观测性。

> 完整说明见 `SPEC.md`，实现拆解见 `tasks/`。README 的完整版本在部署任务中补齐。

## 本地运行

```bash
uv venv
uv pip install -e '.[dev]'
uvicorn app.main:app --port 8080
curl -s localhost:8080/healthz
```

## 测试

```bash
pytest -q
```
