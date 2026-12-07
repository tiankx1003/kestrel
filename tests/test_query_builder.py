"""Query builder: normalization and semantic expansion (SPEC 4.2-4.5)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.config import Settings
from app.errors import ValidationError
from app.models.search import SearchRequest
from app.services.query_builder import build_search_body, normalize_query

DEFAULT_INDEX = "demo"


def make_settings(**overrides) -> Settings:
    values = {
        "auth_required": False,
        "default_page_size": 10,
        "max_page_size": 50,
        "max_result_window": 100,
        "max_query_depth": 4,
        "max_bool_clauses": 3,
    }
    values.update(overrides)
    return Settings(**values)


def build(payload: dict, settings: Settings | None = None) -> dict:
    request = SearchRequest(**payload)
    return build_search_body(DEFAULT_INDEX, request, settings or make_settings()).body


def test_empty_request_defaults():
    assert build({}) == {
        "query": {"match_all": {}},
        "from": 0,
        "size": 10,
        "track_total_hits": 10_000,
    }


def test_bool_single_object_is_normalized_to_array():
    body = build({"query": {"bool": {"must": {"term": {"a": 1}}}}})
    assert body["query"]["bool"]["must"] == [{"term": {"a": 1}}]


def test_bool_array_is_preserved():
    body = build({"query": {"bool": {"should": [{"term": {"a": 1}}, {"term": {"b": 2}}]}}})
    assert len(body["query"]["bool"]["should"]) == 2


def test_minimum_should_match_zero_is_dropped():
    body = build({"query": {"bool": {"should": [{"term": {"a": 1}}], "minimum_should_match": 0}}})
    assert "minimum_should_match" not in body["query"]["bool"]


def test_minimum_should_match_positive_is_kept():
    body = build({"query": {"bool": {"should": [{"term": {"a": 1}}], "minimum_should_match": 1}}})
    assert body["query"]["bool"]["minimum_should_match"] == 1


def test_term_values_are_not_stringified():
    body = build({"query": {"term": {"tenant_id": 1}}})
    assert body["query"]["term"]["tenant_id"] == 1


def test_range_values_are_not_stringified():
    body = build({"query": {"range": {"age": {"gte": 18, "lt": 65}}}})
    assert body["query"]["range"]["age"] == {"gte": 18, "lt": 65}


def test_nested_allows_bool_inside():
    body = build(
        {
            "query": {
                "nested": {
                    "path": "versions",
                    "query": {"bool": {"must": [{"term": {"versions.status": "published"}}]}},
                }
            }
        }
    )
    assert body["query"]["nested"]["query"]["bool"]["must"][0]["term"]


def test_script_is_rejected():
    with pytest.raises(ValidationError, match="不支持脚本类查询"):
        build({"query": {"script": {"script": "doc['a'].value > 1"}}})


def test_unknown_query_type_is_rejected():
    with pytest.raises(ValidationError, match="不支持的查询类型"):
        build({"query": {"telepathy": {}}})


def test_multiple_nodes_at_one_level_is_rejected():
    with pytest.raises(ValidationError, match="每层只能有一个查询节点"):
        build({"query": {"term": {"a": 1}, "exists": {"field": "b"}}})


def test_depth_limit():
    query = {"term": {"a": 1}}
    for _ in range(6):
        query = {"bool": {"must": [query]}}
    with pytest.raises(ValidationError, match="嵌套深度"):
        build({"query": query})


def test_bool_clause_limit():
    clauses = [{"term": {f"f{i}": i}} for i in range(4)]
    with pytest.raises(ValidationError, match="子句数量"):
        build({"query": {"bool": {"must": clauses}}})


def test_size_limit():
    with pytest.raises(ValidationError, match="size 不能超过"):
        build({"size": 51})


def test_result_window_limit():
    with pytest.raises(ValidationError, match="from \\+ size"):
        build({"from": 95, "size": 10})


def test_search_after_conflicts_with_from():
    with pytest.raises(ValidationError, match="search_after"):
        build({"from": 5, "search_after": [1]})


def test_invalid_index_name():
    with pytest.raises(ValidationError):
        build_search_body("Demo Index", SearchRequest(), make_settings())


def test_sort_must_be_a_list():
    with pytest.raises(PydanticValidationError):
        build({"sort": {"field": "desc"}})


def test_source_accepts_shapes():
    body = build({"_source": ["a", "b"]})
    assert body["_source"] == ["a", "b"]
    assert build({"_source": False})["_source"] is False


# -- semantic ---------------------------------------------------------------


def test_semantic_pure_vector():
    body = build({"query": {"semantic": {"field": "embedding", "vector": [0.1, 0.2], "k": 5}}})
    assert body["query"] == {"knn": {"embedding": {"vector": [0.1, 0.2], "k": 5, "boost": 1.0}}}


def test_semantic_splits_weight_between_branches():
    body = build(
        {
            "query": {
                "semantic": {
                    "field": "embedding",
                    "vector": [0.1, 0.2],
                    "dense_weight": 0.7,
                    "text_field": "title",
                    "text_query": "登录失败",
                    "text_operator": "and",
                }
            }
        }
    )
    should = body["query"]["bool"]["should"]
    assert body["query"]["bool"]["minimum_should_match"] == 1
    knn = should[0]["knn"]["embedding"]
    match = should[1]["match"]["title"]
    assert knn["boost"] == pytest.approx(0.7)
    assert match["boost"] == pytest.approx(0.3)
    assert match["operator"] == "and"


def test_semantic_dense_weight_one_drops_text_branch():
    body = build(
        {
            "query": {
                "semantic": {
                    "field": "embedding",
                    "vector": [0.1, 0.2],
                    "dense_weight": 1.0,
                    "text_field": "title",
                    "text_query": "x",
                }
            }
        }
    )
    assert "bool" not in body["query"]
    assert body["query"]["knn"]["embedding"]["boost"] == 1.0


def test_semantic_dense_weight_zero_drops_vector_branch():
    body = build(
        {
            "query": {
                "semantic": {
                    "field": "embedding",
                    "vector": [0.1, 0.2],
                    "dense_weight": 0,
                    "text_field": "title",
                    "text_query": "x",
                }
            }
        }
    )
    assert "knn" not in body["query"]
    assert body["query"]["match"]["title"]["boost"] == pytest.approx(1.0)


def test_semantic_zero_weight_without_text_is_rejected():
    with pytest.raises(ValidationError, match="没有可用的打分来源"):
        build(
            {
                "query": {
                    "semantic": {
                        "field": "embedding",
                        "vector": [0.1, 0.2],
                        "dense_weight": 0,
                    }
                }
            }
        )


def test_semantic_never_emits_zero_boost():
    body = build(
        {
            "query": {
                "semantic": {
                    "field": "embedding",
                    "vector": [0.1, 0.2],
                    "dense_weight": 0.9999999,
                    "text_field": "title",
                    "text_query": "x",
                }
            }
        }
    )
    should = body["query"]["bool"]["should"]
    assert should[0]["knn"]["embedding"]["boost"] > 0
    assert should[1]["match"]["title"]["boost"] > 0


def test_semantic_strips_vector_suffix():
    body = build({"query": {"semantic": {"field": "summary_embedding", "vector": [0.1, 0.2]}}})
    assert "summary" in body["query"]["knn"]


@pytest.mark.parametrize("k", [0, 10_001, -1])
def test_semantic_k_bounds(k):
    with pytest.raises(ValidationError, match="semantic.k"):
        build({"query": {"semantic": {"field": "embedding", "vector": [0.1, 0.2], "k": k}}})


def test_semantic_text_field_requires_query():
    with pytest.raises(ValidationError, match="必须同时提供"):
        build(
            {
                "query": {
                    "semantic": {
                        "field": "embedding",
                        "vector": [0.1, 0.2],
                        "text_field": "title",
                    }
                }
            }
        )


def test_semantic_unknown_field_is_rejected():
    with pytest.raises(ValidationError, match="不支持字段"):
        build({"query": {"semantic": {"field": "e", "vector": [0.1, 0.2], "top_k": 10}}})


# -- branch coverage for validation paths -----------------------------------


def normalize(payload, settings=None):
    return normalize_query(payload, settings or make_settings())


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"bool": []}, "bool 的值必须是对象"),
        ({"bool": {"unknown": 1}}, "bool 不支持子句"),
        ({"bool": {"boost": "high"}}, "bool.boost 必须是数字"),
        ({"bool": {"minimum_should_match": True}}, "minimum_should_match 必须是整数"),
        ({"nested": {"path": "p"}}, "nested 必须包含 path 与 query"),
        ({"nested": {"path": "p", "query": {"match_all": {}}, "bogus": 1}}, "nested 不支持字段"),
        ({"match_all": []}, "match_all 的值必须是对象"),
        ({"exists": {}}, "exists 必须包含 field"),
        ({"knn": {"a": {"vector": [1]}}}, "knn.vector 必须是长度不小于 2"),
        ({"knn": {"a": {"vector": [1, "x"]}}}, "knn.vector 只能包含数字"),
        ({"knn": {"a": {"vector": [1, 2], "k": 0}}}, "knn.k 必须是"),
        ({"knn": {"a": {"vector": [1, 2]}, "b": {}}}, "knn 必须是"),
        ({"knn": {"": {"vector": [1, 2]}}}, "knn 字段名非法"),
        ({"knn": {"a": []}}, "knn 字段值必须包含 vector"),
        ({"multi_match": {"query": "x"}}, "multi_match 必须包含 fields 与 query"),
        ({"multi_match": {"query": "x", "fields": []}}, "multi_match.fields 必须是非空数组"),
        ({"constant_score": {}}, "constant_score 必须包含 filter"),
        ({"term": {}}, "term 不能为空对象"),
    ],
)
def test_invalid_query_nodes(payload, message):
    with pytest.raises(ValidationError) as excinfo:
        normalize(payload)
    assert message in str(excinfo.value)


def test_query_must_be_non_empty_object():
    with pytest.raises(ValidationError, match="非空对象"):
        normalize([])
    with pytest.raises(ValidationError, match="非空对象"):
        normalize({})


def test_minimum_should_match_accepts_percentage():
    body = build(
        {"query": {"bool": {"should": [{"term": {"a": 1}}], "minimum_should_match": "50%"}}}
    )
    assert body["query"]["bool"]["minimum_should_match"] == "50%"


def test_nested_passes_through_extra_options():
    body = build(
        {
            "query": {
                "nested": {
                    "path": "p",
                    "query": {"term": {"p.a": 1}},
                    "score_mode": "avg",
                    "ignore_unmapped": True,
                    "boost": 2,
                }
            }
        }
    )
    nested = body["query"]["nested"]
    assert nested["score_mode"] == "avg"
    assert nested["ignore_unmapped"] is True
    assert nested["boost"] == 2


def test_sort_accepts_string_and_single_key_objects():
    body = build({"sort": ["a", {"b": "desc"}]})
    assert body["sort"] == ["a", {"b": "desc"}]


def test_sort_rejects_multi_key_objects():
    with pytest.raises(ValidationError, match="sort 的元素"):
        build({"sort": [{"a": 1, "b": 2}]})


def test_misc_options_are_passed_through():
    body = build(
        {
            "aggs": {"by_x": {"terms": {"field": "x"}}},
            "highlight": {"fields": {"title": {}}},
            "min_score": 0.5,
            "search_after": [10],
            "timeout": "5s",
            "explain": True,
            "track_total_hits": False,
        }
    )
    assert body["aggs"] == {"by_x": {"terms": {"field": "x"}}}
    assert body["highlight"] == {"fields": {"title": {}}}
    assert body["min_score"] == 0.5
    assert body["search_after"] == [10]
    assert body["timeout"] == "5s"
    assert body["explain"] is True
    assert body["track_total_hits"] is False


def test_aggs_depth_is_limited():
    deep = {"a": {"b": {"c": {"d": {"e": {"f": {}}}}}}}
    with pytest.raises(ValidationError, match="aggs 嵌套深度"):
        build({"aggs": deep})


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"semantic": []}, "semantic 的值必须是对象"),
        ({"semantic": {"field": "9bad", "vector": [1, 2]}}, "semantic.field"),
        ({"semantic": {"field": "v", "vector": [1]}}, "semantic.vector"),
        ({"semantic": {"field": "v", "vector": [1, "a"]}}, "semantic.vector 只能包含数字"),
        ({"semantic": {"field": "v", "vector": [1, 2], "boost": 0}}, "semantic.boost"),
        ({"semantic": {"field": "v", "vector": [1, 2], "dense_weight": 1.5}}, "dense_weight"),
        ({"semantic": {"field": "v", "vector": [1, 2], "text_field": "t"}}, "必须同时提供"),
        (
            {"semantic": {"field": "v", "vector": [1, 2], "text_field": "t", "text_query": ""}},
            "text_query",
        ),
        (
            {
                "semantic": {
                    "field": "v",
                    "vector": [1, 2],
                    "text_field": "t",
                    "text_query": "q",
                    "text_operator": "xor",
                }
            },
            "text_operator",
        ),
    ],
)
def test_invalid_semantic_nodes(payload, message):
    with pytest.raises(ValidationError) as excinfo:
        normalize(payload)
    assert message in str(excinfo.value)


def test_semantic_boost_is_clamped_above_zero():
    body = build(
        {
            "query": {
                "semantic": {
                    "field": "v",
                    "vector": [1, 2],
                    "dense_weight": 1e-9,
                    "text_field": "t",
                    "text_query": "q",
                }
            }
        }
    )
    should = body["query"]["bool"]["should"]
    assert should[0]["knn"]["v"]["boost"] == pytest.approx(0.000001)
    assert should[1]["match"]["t"]["boost"] == pytest.approx(1.0)
