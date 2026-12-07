"""HTTP routes for index, search and data operations (SPEC 3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth import require_auth
from app.clients.opensearch import get_os_client
from app.config import Settings
from app.envelope import ok
from app.models.bulk import BulkWriteRequest, DeleteByIdsRequest, DeleteByQueryRequest
from app.models.index import AddFieldsRequest, CreateIndexRequest, DeleteFieldsRequest
from app.models.search import SearchRequest
from app.services import data_service, index_service
from app.services.search_service import search_documents

router = APIRouter(prefix="/kestrel", tags=["indices"], dependencies=[Depends(require_auth)])


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _remember_took(request: Request, data: dict) -> dict:
    took = data.get("took")
    if took is not None:
        request.state.took = took
    return data


@router.put("/indices/{index}")
async def create_index_route(index: str, body: CreateIndexRequest, request: Request) -> dict:
    """Create an index from a flat field list."""
    data = await index_service.create_index(index, body, client=get_os_client(request))
    return ok(data)


@router.get("/indices/{index}")
async def get_index_route(index: str, request: Request) -> dict:
    """Describe an index: field types, vector fields, settings and raw mapping."""
    data = await index_service.get_index_details(index, client=get_os_client(request))
    return ok(data)


@router.post("/indices/{index}/_mapping")
async def add_fields_route(index: str, body: AddFieldsRequest, request: Request) -> dict:
    """Append fields to an existing index."""
    data = await index_service.add_fields(index, body, client=get_os_client(request))
    return ok(data)


@router.delete("/indices/{index}/_mapping")
async def delete_fields_route(index: str, body: DeleteFieldsRequest, request: Request) -> dict:
    """Always 501: OpenSearch cannot remove fields from a mapping."""
    data = await index_service.delete_fields(index, body, client=get_os_client(request))
    return ok(data)


@router.delete("/indices/{index}")
async def delete_index_route(index: str, request: Request) -> dict:
    """Delete an index and all of its documents."""
    data = await index_service.delete_index(index, client=get_os_client(request))
    return ok(data)


@router.post("/indices/{index}/_search")
async def search(index: str, body: SearchRequest, request: Request) -> dict:
    """Run a query against one index and return the upstream payload unchanged."""
    data = await search_documents(
        index,
        body,
        client=get_os_client(request),
        settings=_settings(request),
    )
    return ok(_remember_took(request, data))


@router.post("/indices/{index}/_bulk")
async def bulk_write_route(index: str, body: BulkWriteRequest, request: Request) -> dict:
    """Write documents in one _bulk round trip."""
    data = await data_service.bulk_write(
        index,
        body,
        client=get_os_client(request),
        settings=_settings(request),
    )
    return ok(_remember_took(request, data))


@router.post("/indices/{index}/_delete_by_query")
async def delete_by_query_route(index: str, body: DeleteByQueryRequest, request: Request) -> dict:
    """Delete every document matching a query."""
    data = await data_service.delete_by_query(
        index,
        body,
        client=get_os_client(request),
        settings=_settings(request),
    )
    return ok(_remember_took(request, data))


@router.post("/indices/{index}/_delete")
async def delete_by_ids_route(index: str, body: DeleteByIdsRequest, request: Request) -> dict:
    """Delete documents by id in one _bulk round trip."""
    data = await data_service.delete_by_ids(
        index,
        body,
        client=get_os_client(request),
        settings=_settings(request),
    )
    return ok(data)
