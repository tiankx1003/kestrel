#!/bin/bash
# OpenSearch 向量检索常用 CRUD 示例
# 前提：OpenSearch 运行于 localhost:9200，且已禁用安全插件
# 依赖：curl, jq

OS_HOST="http://localhost:9200"
INDEX_NAME="vector-demo"

# ------------------------------------------------------------
# 1. 创建索引（包含 knn_vector 字段）
# dimension 必须与你的向量维度一致，此处以 4 维为例
# ------------------------------------------------------------
create_index() {
  echo ">>> 创建索引: $INDEX_NAME"
  curl -s -X PUT "$OS_HOST/$INDEX_NAME" \
    -H 'Content-Type: application/json' \
    -d '{
      "settings": {
        "index": {
          "knn": true,
          "number_of_shards": 1,
          "number_of_replicas": 0
        }
      },
      "mappings": {
        "properties": {
          "title": { "type": "text" },
          "category": { "type": "keyword" },
          "embedding": {
            "type": "knn_vector",
            "dimension": 4,
            "method": {
              "name": "hnsw",
              "engine": "lucene",
              "space_type": "cosinesimil"
            }
          }
        }
      }
    }' | jq .
}

# ------------------------------------------------------------
# 2. 写入单条文档（指定 ID）
# ------------------------------------------------------------
index_document() {
  echo ">>> 写入文档 (ID: doc1)"
  curl -s -X PUT "$OS_HOST/$INDEX_NAME/_doc/doc1" \
    -H 'Content-Type: application/json' \
    -d '{
      "title": "OpenSearch 向量入门",
      "category": "tutorial",
      "embedding": [0.1, 0.2, 0.3, 0.4]
    }' | jq .
}

# ------------------------------------------------------------
# 3. 批量写入文档（Bulk API）
# 注意：Bulk 请求体末尾必须有一个换行符
# ------------------------------------------------------------
bulk_index() {
  echo ">>> 批量写入文档"
  curl -s -X POST "$OS_HOST/_bulk" \
    -H 'Content-Type: application/json' \
    -d '
{"index":{"_index":"'"$INDEX_NAME"'","_id":"doc2"}}
{"title":"Docker Compose 部署","category":"devops","embedding":[0.5,0.6,0.7,0.8]}
{"index":{"_index":"'"$INDEX_NAME"'","_id":"doc3"}}
{"title":"k-NN 近似搜索","category":"vector","embedding":[0.9,0.1,0.2,0.3]}
' | jq .
}

# ------------------------------------------------------------
# 4. 根据 ID 查询单条文档
# ------------------------------------------------------------
get_document() {
  echo ">>> 查询文档 (ID: doc1)"
  curl -s -X GET "$OS_HOST/$INDEX_NAME/_doc/doc1" | jq .
}

# ------------------------------------------------------------
# 5. 向量相似度搜索（k-NN 查询）
# 搜索与查询向量最相似的 k 个文档
# ------------------------------------------------------------
knn_search() {
  echo ">>> k-NN 向量搜索 (查询向量: [0.1, 0.2, 0.3, 0.4])"
  curl -s -X POST "$OS_HOST/$INDEX_NAME/_search" \
    -H 'Content-Type: application/json' \
    -d '{
      "size": 3,
      "query": {
        "knn": {
          "embedding": {
            "vector": [0.1, 0.2, 0.3, 0.4],
            "k": 3
          }
        }
      }
    }' | jq .
}

# ------------------------------------------------------------
# 6. 带过滤条件的向量搜索
# 先做 k-NN 搜索，再通过 bool filter 过滤 category
# ------------------------------------------------------------
knn_search_with_filter() {
  echo ">>> k-NN 搜索 + 过滤 (category = tutorial)"
  curl -s -X POST "$OS_HOST/$INDEX_NAME/_search" \
    -H 'Content-Type: application/json' \
    -d '{
      "size": 3,
      "query": {
        "bool": {
          "must": [
            {
              "knn": {
                "embedding": {
                  "vector": [0.1, 0.2, 0.3, 0.4],
                  "k": 10
                }
              }
            }
          ],
          "filter": [
            { "term": { "category": "tutorial" } }
          ]
        }
      }
    }' | jq .
}

# ------------------------------------------------------------
# 7. 更新文档（全量替换）
# ------------------------------------------------------------
update_document() {
  echo ">>> 更新文档 (ID: doc1)"
  curl -s -X PUT "$OS_HOST/$INDEX_NAME/_doc/doc1" \
    -H 'Content-Type: application/json' \
    -d '{
      "title": "OpenSearch 向量检索进阶",
      "category": "advanced",
      "embedding": [0.2, 0.3, 0.4, 0.5]
    }' | jq .
}

# ------------------------------------------------------------
# 8. 删除文档
# ------------------------------------------------------------
delete_document() {
  echo ">>> 删除文档 (ID: doc1)"
  curl -s -X DELETE "$OS_HOST/$INDEX_NAME/_doc/doc1" | jq .
}

# ------------------------------------------------------------
# 9. 删除索引（清理环境）
# ------------------------------------------------------------
delete_index() {
  echo ">>> 删除索引: $INDEX_NAME"
  curl -s -X DELETE "$OS_HOST/$INDEX_NAME" | jq .
}

# ------------------------------------------------------------
# 主流程：按顺序执行演示（可按需注释）
# ------------------------------------------------------------
create_index
index_document
bulk_index
# 刷新索引使数据立即可搜
curl -s -X POST "$OS_HOST/$INDEX_NAME/_refresh" | jq .
get_document
knn_search
knn_search_with_filter
update_document
delete_document
# delete_index   # 取消注释以删除索引