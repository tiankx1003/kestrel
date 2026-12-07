"""Index lifecycle orchestration (SPEC 5)."""

from __future__ import annotations

from typing import Any

from app.clients.opensearch import OpenSearchClient
from app.errors import ConflictError, NotFoundError, UnsupportedError, ValidationError
from app.models.index import (
    AddFieldsRequest,
    CreateIndexRequest,
    DeleteFieldsRequest,
    FieldDef,
    FieldType,
)
from app.services.query_builder import validate_index_name

DEFAULT_SHARDS = 1
DEFAULT_REPLICAS = 0


def build_mapping(fields: list[FieldDef]) -> tuple[dict[str, Any], list[str]]:
    properties: dict[str, Any] = {}
    vector_fields: list[str] = []
    for field in fields:
        properties[field.name] = _field_mapping(field)
        if field.type is FieldType.vector:
            vector_fields.append(field.name)
    return properties, vector_fields


def _field_mapping(field: FieldDef) -> dict[str, Any]:
    if field.type is FieldType.vector:
        return {
            "type": "knn_vector",
            "dimension": field.dimension,
            "method": {
                "name": field.method or "hnsw",
                "engine": field.engine or "lucene",
                "space_type": field.space_type or "cosinesimil",
            },
        }
    if field.type is FieldType.text:
        mapping: dict[str, Any] = {"type": "text"}
        if field.with_keyword_subfield:
            mapping["fields"] = {"keyword": {"type": "keyword", "ignore_above": 256}}
        return mapping
    if field.type in (FieldType.date, FieldType.datetime, FieldType.timestamp):
        mapping = {"type": "date"}
        if field.format:
            mapping["format"] = field.format
        return mapping
    return {"type": field.type.value}


async def create_index(
    index: str,
    request: CreateIndexRequest,
    *,
    client: OpenSearchClient,
) -> dict[str, Any]:
    validate_index_name(index)
    if await _index_exists(client, index):
        raise ConflictError(f"索引已存在：{index}")

    properties, vector_fields = build_mapping(request.fields)
    index_settings: dict[str, Any] = {
        "number_of_shards": DEFAULT_SHARDS,
        "number_of_replicas": DEFAULT_REPLICAS,
    }
    if request.settings is not None:
        index_settings.update(request.settings.model_dump(exclude_none=True))
    if vector_fields:
        index_settings["knn"] = True

    response = await client.create_index(
        index,
        {"settings": index_settings, "mappings": {"properties": properties}},
    )
    return {
        "index": index,
        "acknowledged": bool(response.get("acknowledged", False)),
        "shards_acknowledged": bool(response.get("shards_acknowledged", False)),
        "field_count": len(request.fields),
        "vector_fields": vector_fields,
    }


async def get_index_details(index: str, *, client: OpenSearchClient) -> dict[str, Any]:
    validate_index_name(index)
    response = _index_payload(await client.get_index(index), index)
    raw_mappings = response.get("mappings") or {}
    properties = raw_mappings.get("properties") or {}

    field_types: list[dict[str, Any]] = []
    vector_fields: list[str] = []
    for name, spec in properties.items():
        if not isinstance(spec, dict):
            continue
        entry: dict[str, Any] = {"name": name, "type": spec.get("type")}
        if spec.get("type") == "knn_vector":
            entry["dimension"] = spec.get("dimension")
            vector_fields.append(name)
        field_types.append(entry)

    raw_settings = (response.get("settings") or {}).get("index") or {}
    picked_settings = {
        key: raw_settings[key]
        for key in ("number_of_shards", "number_of_replicas", "refresh_interval")
        if key in raw_settings
    }
    return {
        "index": index,
        "storage_type": "OPENSEARCH",
        "field_types": field_types,
        "vector_fields": vector_fields,
        "settings": picked_settings,
        "mappings": raw_mappings,
    }


async def add_fields(
    index: str,
    request: AddFieldsRequest,
    *,
    client: OpenSearchClient,
) -> dict[str, Any]:
    validate_index_name(index)
    existing = _index_payload(await client.get_index(index), index)
    existing_names = set(((existing.get("mappings") or {}).get("properties") or {}).keys())

    conflicts = [field.name for field in request.fields if field.name in existing_names]
    if conflicts:
        raise ValidationError(
            "字段已存在：" + ", ".join(conflicts),
            errors=[
                {"loc": ["fields", name], "msg": "字段已存在", "type": "value_error"}
                for name in conflicts
            ],
        )

    properties, vector_fields = build_mapping(request.fields)
    response = await client.put_mapping(index, {"properties": properties})
    return {
        "index": index,
        "acknowledged": bool(response.get("acknowledged", False)),
        "added_fields": [field.name for field in request.fields],
        "vector_fields": vector_fields,
    }


async def delete_fields(
    index: str,
    request: DeleteFieldsRequest,
    *,
    client: OpenSearchClient,
) -> dict[str, Any]:
    validate_index_name(index)
    existing = _index_payload(await client.get_index(index), index)
    existing_names = set(((existing.get("mappings") or {}).get("properties") or {}).keys())

    unknown = [name for name in request.fields if name not in existing_names]
    if unknown:
        raise ValidationError("字段不存在：" + ", ".join(unknown))

    raise UnsupportedError(
        "OpenSearch 不支持删除已存在字段；请新建索引并用 _reindex 迁移，迁移完成后切换读路径",
        data={"index": index, "fields": request.fields},
    )


async def delete_index(index: str, *, client: OpenSearchClient) -> dict[str, Any]:
    validate_index_name(index)
    response = await client.delete_index(index)
    return {"index": index, "acknowledged": bool(response.get("acknowledged", False))}


def _index_payload(response: dict[str, Any], index: str) -> dict[str, Any]:
    """GET /{index} returns {index: {...}}; accept a flat payload too."""
    nested = response.get(index)
    if isinstance(nested, dict):
        return nested
    return response


async def _index_exists(client: OpenSearchClient, index: str) -> bool:
    try:
        await client.get_index(index)
        return True
    except NotFoundError:
        return False
