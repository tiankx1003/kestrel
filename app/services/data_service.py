"""Bulk write and delete orchestration (SPEC 6)."""

from __future__ import annotations

import json
from typing import Any

from app.clients.opensearch import OpenSearchClient
from app.config import Settings
from app.errors import ValidationError
from app.models.bulk import BulkWriteRequest, DeleteByIdsRequest, DeleteByQueryRequest
from app.services.query_builder import normalize_query, validate_index_name

MAX_REPORTED_ERRORS = 20


def _json_line(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _ndjson(lines: list[str]) -> str:
    return "\n".join(lines) + "\n"


def _reason(item: dict[str, Any]) -> str:
    error = item.get("error")
    if isinstance(error, dict):
        reason = error.get("reason") or error.get("type")
        if reason:
            return str(reason)
    return "unknown error"


async def bulk_write(
    index: str,
    request: BulkWriteRequest,
    *,
    client: OpenSearchClient,
    settings: Settings,
) -> dict[str, Any]:
    validate_index_name(index)
    if len(request.docs) > settings.max_bulk_docs:
        raise ValidationError(f"docs 数量不能超过 {settings.max_bulk_docs}")

    _validate_documents(request.docs, request.id_field)

    lines: list[str] = []
    for doc in request.docs:
        meta: dict[str, Any] = {"_index": index}
        if request.id_field is not None:
            meta["_id"] = str(doc[request.id_field])
        lines.append(_json_line({"index": meta}))
        lines.append(_json_line(doc))

    response = await client.bulk(index, _ndjson(lines), refresh=request.refresh)
    items = response.get("items") or []

    inserted = 0
    errors: list[dict[str, Any]] = []
    for position, item in enumerate(items):
        result = item.get("index") or item.get("create") or {}
        status = result.get("status")
        if isinstance(status, int) and status < 300 and not result.get("error"):
            inserted += 1
            continue
        errors.append(
            {
                "position": position,
                "id": result.get("_id"),
                "reason": _reason(result),
            }
        )

    return {
        "index": index,
        "took": response.get("took"),
        "total": len(request.docs),
        "inserted": inserted,
        "failed": len(errors),
        "errors": errors[:MAX_REPORTED_ERRORS],
    }


def _validate_documents(docs: list[dict[str, Any]], id_field: str | None) -> None:
    for position, doc in enumerate(docs):
        if not isinstance(doc, dict) or not doc:
            raise ValidationError(f"第 {position + 1} 条文档必须是非空对象")
    if id_field is None:
        return

    seen: set[str] = set()
    for position, doc in enumerate(docs):
        value = doc.get(id_field)
        if value is None or str(value) == "":
            raise ValidationError(f"第 {position + 1} 条文档缺少 {id_field}")
        doc_id = str(value)
        if doc_id in seen:
            raise ValidationError(f"文档 ID 重复：{doc_id}（第 {position + 1} 条）")
        seen.add(doc_id)


async def delete_by_query(
    index: str,
    request: DeleteByQueryRequest,
    *,
    client: OpenSearchClient,
    settings: Settings,
) -> dict[str, Any]:
    validate_index_name(index)
    body: dict[str, Any] = {
        "query": normalize_query(request.query, settings),
        "conflicts": request.conflicts,
    }
    if request.refresh:
        body["refresh"] = True
    if request.max_docs is not None:
        body["max_docs"] = request.max_docs

    response = await client.delete_by_query(index, body)
    failures = response.get("failures") or []
    truncated = len(failures) > MAX_REPORTED_ERRORS
    data: dict[str, Any] = {
        "index": index,
        "took": response.get("took"),
        "deleted": response.get("deleted", 0),
        "version_conflicts": response.get("version_conflicts", 0),
        "failures": failures[:MAX_REPORTED_ERRORS],
    }
    if truncated:
        data["truncated"] = True
    return data


async def delete_by_ids(
    index: str,
    request: DeleteByIdsRequest,
    *,
    client: OpenSearchClient,
    settings: Settings,
) -> dict[str, Any]:
    validate_index_name(index)
    unique_ids = list(dict.fromkeys(request.ids))
    if len(unique_ids) > settings.max_delete_ids:
        raise ValidationError(f"ids 数量不能超过 {settings.max_delete_ids}")

    lines = [_json_line({"delete": {"_index": index, "_id": doc_id}}) for doc_id in unique_ids]
    response = await client.bulk(
        index,
        _ndjson(lines),
        refresh="true" if request.refresh else None,
    )

    deleted = 0
    not_found = 0
    errors: list[dict[str, Any]] = []
    for position, item in enumerate(response.get("items") or []):
        result = item.get("delete") or {}
        if result.get("result") == "deleted":
            deleted += 1
        elif result.get("result") == "not_found":
            not_found += 1
        else:
            errors.append(
                {"position": position, "id": result.get("_id"), "reason": _reason(result)}
            )

    return {
        "index": index,
        "requested": len(unique_ids),
        "deleted": deleted,
        "not_found": not_found,
        "errors": errors[:MAX_REPORTED_ERRORS],
    }
