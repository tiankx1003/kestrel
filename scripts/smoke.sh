#!/usr/bin/env bash
# 端到端冒烟：针对已启动的 compose 环境，不负责启停容器。
set -euo pipefail

BASE_URL="${KESTREL_URL:-http://localhost:8080}"
TOKEN="${KESTREL_TOKEN:-dev-token}"
INDEX="${SMOKE_INDEX:-smoke_demo}"

for bin in curl jq; do
  command -v "$bin" >/dev/null 2>&1 || { echo "缺少依赖：$bin"; exit 1; }
done

auth=(-H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json")
pass=0

step() { printf '\n>>> %s\n' "$1"; }
check() { pass=$((pass + 1)); }

step "就绪探针"
curl -sf "${BASE_URL}/readyz" | jq -e '.status == "ok"' >/dev/null
check

step "清理可能残留的索引"
curl -s -X DELETE "${BASE_URL}/kestrel/indices/${INDEX}" "${auth[@]}" >/dev/null || true

step "创建索引"
curl -sf -X PUT "${BASE_URL}/kestrel/indices/${INDEX}" "${auth[@]}" -d '{
  "fields": [
    {"name": "case_id", "type": "keyword"},
    {"name": "title", "type": "text"},
    {"name": "embedding", "type": "vector", "dimension": 4}
  ]
}' | jq -e '.code == 0 and .data.field_count == 3 and (.data.log_id | test("^[0-9a-f]{32}$"))' >/dev/null
check

step "批量写入两条"
curl -sf -X POST "${BASE_URL}/kestrel/indices/${INDEX}/_bulk" "${auth[@]}" -d '{
  "docs": [
    {"case_id": "c1", "title": "登录失败", "embedding": [0.1, 0.2, 0.3, 0.4]},
    {"case_id": "c2", "title": "费用规则", "embedding": [0.2, 0.3, 0.4, 0.5]}
  ],
  "id_field": "case_id",
  "refresh": "true"
}' | jq -e '.code == 0 and .data.inserted == 2 and .data.failed == 0' >/dev/null
check

step "检索全部"
curl -sf -X POST "${BASE_URL}/kestrel/indices/${INDEX}/_search" "${auth[@]}" -d '{
  "query": {"match_all": {}},
  "size": 10
}' | jq -e '.code == 0 and .data.hits.total.value == 2' >/dev/null
check

step "按 ID 删除一条"
curl -sf -X POST "${BASE_URL}/kestrel/indices/${INDEX}/_delete" "${auth[@]}" -d '{
  "ids": ["c2"],
  "refresh": true
}' | jq -e '.code == 0 and .data.deleted == 1' >/dev/null
check

step "再次检索应只剩一条"
curl -sf -X POST "${BASE_URL}/kestrel/indices/${INDEX}/_search" "${auth[@]}" -d '{
  "query": {"match_all": {}},
  "size": 10
}' | jq -e '.data.hits.total.value == 1 and .data.hits.hits[0]._source.case_id == "c1"' >/dev/null
check

step "semantic 查询可执行"
curl -sf -X POST "${BASE_URL}/kestrel/indices/${INDEX}/_search" "${auth[@]}" -d '{
  "query": {"semantic": {"field": "embedding", "vector": [0.1, 0.2, 0.3, 0.4], "k": 2}},
  "size": 2
}' | jq -e '.code == 0 and (.data.hits.hits | length) >= 1' >/dev/null
check

step "删除索引"
curl -sf -X DELETE "${BASE_URL}/kestrel/indices/${INDEX}" "${auth[@]}" \
  | jq -e '.code == 0 and .data.acknowledged == true' >/dev/null
check

step "删除后检索应返回 404 包络"
curl -s -X POST "${BASE_URL}/kestrel/indices/${INDEX}/_search" "${auth[@]}" -d '{"query": {"match_all": {}}}' \
  | jq -e '.code == 40400' >/dev/null
check

printf '\nSMOKE OK (%d checks)\n' "$pass"
