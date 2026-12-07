"""Translate the public DSL into an OpenSearch request body (SPEC 4.2-4.5).

Pure functions only: no IO, no environment access. All limits come from Settings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.errors import ValidationError
from app.models.search import SearchRequest

INDEX_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,254}$")
FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,254}$")

ALLOWED_NODES = frozenset(
    {
        "bool",
        "term",
        "terms",
        "range",
        "wildcard",
        "exists",
        "nested",
        "match",
        "match_phrase",
        "multi_match",
        "constant_score",
        "knn",
        "semantic",
        "match_all",
        "ids",
    }
)
FORBIDDEN_NODES = frozenset({"script", "script_score", "script_fields", "runtime_mappings"})
BOOL_CLAUSES = ("must", "should", "must_not", "filter")


@dataclass(frozen=True)
class BuildResult:
    index: str
    body: dict[str, Any]


def validate_index_name(index: str) -> None:
    if not INDEX_RE.match(index):
        raise ValidationError(
            "索引名非法：须小写开头，仅含小写字母、数字、点、下划线、连字符，长度 1-255",
            errors=[{"loc": ["index"], "msg": "索引名不符合规范", "type": "value_error"}],
        )


def build_search_body(index: str, request: SearchRequest, settings: Settings) -> BuildResult:
    validate_index_name(index)

    from_ = request.from_ or 0
    size = request.size if request.size is not None else settings.default_page_size
    if size > settings.max_page_size:
        raise ValidationError(f"size 不能超过 {settings.max_page_size}")
    if from_ + size > settings.max_result_window:
        raise ValidationError(
            f"from + size 不能超过 {settings.max_result_window}，深分页请使用 search_after"
        )
    if request.search_after and from_ > 0:
        raise ValidationError("search_after 与 from>0 不能同时使用")

    normalized = normalize_query(
        request.query if request.query is not None else {"match_all": {}}, settings
    )

    body: dict[str, Any] = {"query": normalized}
    if request.source is not None:
        _validate_source(request.source)
        body["_source"] = request.source
    if request.sort is not None:
        _validate_sort(request.sort)
        if request.sort:
            body["sort"] = request.sort
    body["from"] = from_
    body["size"] = size
    if request.aggs:
        _check_depth(request.aggs, settings.max_query_depth, "aggs")
        body["aggs"] = request.aggs
    if request.highlight:
        _check_depth(request.highlight, settings.max_query_depth, "highlight")
        body["highlight"] = request.highlight
    if request.min_score is not None:
        body["min_score"] = request.min_score
    if request.search_after:
        body["search_after"] = request.search_after
    body["track_total_hits"] = (
        request.track_total_hits if request.track_total_hits is not None else 10_000
    )
    if request.timeout:
        body["timeout"] = request.timeout
    if request.explain:
        body["explain"] = True
    return BuildResult(index=index, body=body)


def normalize_query(node: Any, settings: Settings, depth: int = 0) -> dict[str, Any]:
    if depth > settings.max_query_depth:
        raise ValidationError(f"查询嵌套深度不能超过 {settings.max_query_depth}")
    if not isinstance(node, dict) or not node:
        raise ValidationError("query 必须是包含一个查询节点的非空对象")
    if len(node) != 1:
        raise ValidationError(
            "每层只能有一个查询节点，收到：" + ", ".join(sorted(str(k) for k in node))
        )

    key, value = next(iter(node.items()))
    if key in FORBIDDEN_NODES:
        raise ValidationError("不支持脚本类查询")
    if key not in ALLOWED_NODES:
        raise ValidationError(
            f"不支持的查询类型：{key}；允许的类型：{', '.join(sorted(ALLOWED_NODES))}"
        )

    if key == "bool":
        return {"bool": _normalize_bool(value, settings, depth)}
    if key == "nested":
        return {"nested": _normalize_nested(value, settings, depth)}
    if key == "semantic":
        expanded = expand_semantic(value, settings)
        return normalize_query(expanded, settings, depth)
    if key == "match_all":
        if not isinstance(value, dict):
            raise ValidationError("match_all 的值必须是对象")
        return {"match_all": value}
    if key == "exists":
        if not isinstance(value, dict) or "field" not in value:
            raise ValidationError("exists 必须包含 field")
        return {"exists": value}
    if key == "knn":
        return {"knn": _normalize_knn(value)}
    return {key: _normalize_leaf(key, value)}


def _normalize_bool(value: Any, settings: Settings, depth: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError("bool 的值必须是对象")
    out: dict[str, Any] = {}
    for clause, raw in value.items():
        if clause in BOOL_CLAUSES:
            items = raw if isinstance(raw, list) else [raw]
            if not items:
                continue
            if len(items) > settings.max_bool_clauses:
                raise ValidationError(
                    f"bool.{clause} 的子句数量不能超过 {settings.max_bool_clauses}"
                )
            out[clause] = [normalize_query(item, settings, depth + 1) for item in items]
        elif clause == "minimum_should_match":
            normalized_min = _normalize_minimum_should_match(raw)
            if normalized_min is not None:
                out[clause] = normalized_min
        elif clause == "boost":
            if not isinstance(raw, int | float) or isinstance(raw, bool):
                raise ValidationError("bool.boost 必须是数字")
            out[clause] = raw
        else:
            raise ValidationError(f"bool 不支持子句：{clause}")
    return out


def _normalize_minimum_should_match(raw: Any) -> int | str | None:
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        raise ValidationError("minimum_should_match 必须是整数或百分比字符串")
    if isinstance(raw, int) and raw <= 0:
        return None
    return raw


def _normalize_nested(value: Any, settings: Settings, depth: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError("nested 的值必须是对象")
    if "path" not in value or "query" not in value:
        raise ValidationError("nested 必须包含 path 与 query")
    allowed = {"path", "query", "score_mode", "ignore_unmapped", "boost", "inner_hits"}
    unknown = set(value) - allowed
    if unknown:
        raise ValidationError("nested 不支持字段：" + ", ".join(sorted(unknown)))
    out: dict[str, Any] = {
        "path": value["path"],
        "query": normalize_query(value["query"], settings, depth + 1),
    }
    for key in ("score_mode", "ignore_unmapped", "boost", "inner_hits"):
        if key in value:
            out[key] = value[key]
    return out


def _normalize_knn(value: Any) -> dict[str, Any]:
    """OpenSearch shape: {"knn": {"<field>": {"vector": [...], "k": n}}}."""
    if not isinstance(value, dict) or len(value) != 1:
        raise ValidationError('knn 必须是 {"<字段名>": {"vector": [...]}} 形式')
    field, spec = next(iter(value.items()))
    if not isinstance(field, str) or not FIELD_RE.match(field):
        raise ValidationError("knn 字段名非法")
    if not isinstance(spec, dict) or "vector" not in spec:
        raise ValidationError("knn 字段值必须包含 vector")
    vector = spec["vector"]
    if not isinstance(vector, list) or len(vector) < 2:
        raise ValidationError("knn.vector 必须是长度不小于 2 的数值数组")
    if not all(isinstance(item, int | float) and not isinstance(item, bool) for item in vector):
        raise ValidationError("knn.vector 只能包含数字")
    if "k" in spec and (
        not isinstance(spec["k"], int)
        or isinstance(spec["k"], bool)
        or not 1 <= spec["k"] <= 10_000
    ):
        raise ValidationError("knn.k 必须是 1 到 10000 之间的整数")
    return value


def _normalize_leaf(key: str, value: Any) -> Any:
    if not isinstance(value, dict):
        raise ValidationError(f"{key} 的值必须是对象")
    if key == "multi_match":
        if "fields" not in value or "query" not in value:
            raise ValidationError("multi_match 必须包含 fields 与 query")
        if not isinstance(value["fields"], list) or not value["fields"]:
            raise ValidationError("multi_match.fields 必须是非空数组")
    if key == "constant_score" and "filter" not in value:
        raise ValidationError("constant_score 必须包含 filter")
    if key in {"term", "terms", "range", "wildcard", "match", "match_phrase"} and not value:
        raise ValidationError(f"{key} 不能为空对象")
    return value


def expand_semantic(value: Any, settings: Settings) -> dict[str, Any]:
    """Expand the `semantic` node per SPEC 4.3. Never emits a zero boost."""
    if not isinstance(value, dict):
        raise ValidationError("semantic 的值必须是对象")
    allowed = {
        "field",
        "vector",
        "k",
        "dense_weight",
        "text_field",
        "text_query",
        "text_operator",
        "boost",
    }
    unknown = set(value) - allowed
    if unknown:
        raise ValidationError("semantic 不支持字段：" + ", ".join(sorted(unknown)))

    field = value.get("field")
    if not isinstance(field, str) or not FIELD_RE.match(field):
        raise ValidationError("semantic.field 必须是合法字段名")

    vector = value.get("vector")
    if not isinstance(vector, list) or len(vector) < 2:
        raise ValidationError("semantic.vector 必须是长度不小于 2 的数值数组")
    if not all(isinstance(item, int | float) and not isinstance(item, bool) for item in vector):
        raise ValidationError("semantic.vector 只能包含数字")

    k = value.get("k", 10)
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= 10_000:
        raise ValidationError("semantic.k 必须是 1 到 10000 之间的整数")

    dense_weight = value.get("dense_weight", 1.0)
    if (
        not isinstance(dense_weight, int | float)
        or isinstance(dense_weight, bool)
        or not 0 <= float(dense_weight) <= 1
    ):
        raise ValidationError("semantic.dense_weight 必须在 [0, 1] 之间")

    boost = value.get("boost", 1.0)
    if not isinstance(boost, int | float) or isinstance(boost, bool) or float(boost) <= 0:
        raise ValidationError("semantic.boost 必须是正数")

    text_field = value.get("text_field")
    text_query = value.get("text_query")
    if (text_field is None) != (text_query is None):
        raise ValidationError("semantic.text_field 与 semantic.text_query 必须同时提供")
    text_field_ok = isinstance(text_field, str) and bool(FIELD_RE.match(text_field))
    if text_field is not None and not text_field_ok:
        raise ValidationError("semantic.text_field 必须是合法字段名")
    if text_query is not None and (not isinstance(text_query, str) or not text_query.strip()):
        raise ValidationError("semantic.text_query 必须是非空字符串")

    operator = value.get("text_operator", "or")
    if operator not in {"and", "or"}:
        raise ValidationError("semantic.text_operator 只能是 and 或 or")

    vector_field = _strip_vector_suffix(field)
    base = float(boost)
    dw = float(dense_weight)

    knn_clause = {"knn": {vector_field: {"vector": vector, "k": k, "boost": _weight(base * dw)}}}
    match_clause = None
    if text_field is not None:
        match_clause = {
            "match": {
                text_field: {
                    "query": text_query,
                    "operator": operator,
                    "boost": _weight(base * (1 - dw)),
                }
            }
        }

    if match_clause is None:
        if dw == 0:
            raise ValidationError("dense_weight=0 且未提供 text_field，没有可用的打分来源")
        return knn_clause
    if dw >= 1:
        return knn_clause
    if dw <= 0:
        return match_clause
    return {"bool": {"should": [knn_clause, match_clause], "minimum_should_match": 1}}


def _weight(raw: float) -> float:
    """Rounded, strictly positive weight: zero would silently disable a branch."""
    return max(round(raw, 6), 0.000001)


def _strip_vector_suffix(field: str) -> str:
    for suffix in ("_embedding", "_vector"):
        if field.endswith(suffix) and len(field) > len(suffix):
            return field[: -len(suffix)]
    return field


def _validate_source(source: Any) -> None:
    if isinstance(source, bool):
        return
    if isinstance(source, list) and all(isinstance(item, str) for item in source):
        return
    if isinstance(source, dict):
        return
    raise ValidationError("_source 必须是布尔值、字符串数组或对象")


def _validate_sort(sort: Any) -> None:
    if not isinstance(sort, list):
        raise ValidationError("sort 必须是数组")
    for item in sort:
        if isinstance(item, str):
            continue
        if isinstance(item, dict) and len(item) == 1:
            continue
        raise ValidationError("sort 的元素必须是字段名，或只含一个字段的对象")


def _check_depth(node: Any, max_depth: int, label: str, depth: int = 0) -> None:
    if depth > max_depth:
        raise ValidationError(f"{label} 嵌套深度不能超过 {max_depth}")
    if isinstance(node, dict):
        for value in node.values():
            _check_depth(value, max_depth, label, depth + 1)
    elif isinstance(node, list):
        for value in node:
            _check_depth(value, max_depth, label, depth + 1)
