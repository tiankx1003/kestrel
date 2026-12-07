"""HTTP routes for index, search and data operations (SPEC 3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth import require_auth
from app.clients.opensearch import get_os_client
from app.config import Settings
from app.envelope import ok
from app.models.search import SearchRequest
from app.services.search_service import search_documents

router = APIRouter(prefix="/kestrel", tags=["indices"], dependencies=[Depends(require_auth)])


def _settings(request: Request) -> Settings:
    return request.app.state.settings


@router.post("/indices/{index}/_search")
async def search(index: str, body: SearchRequest, request: Request) -> dict:
    """Run a query against one index and return the upstream payload unchanged."""
    data = await search_documents(
        index,
        body,
        client=get_os_client(request),
        settings=_settings(request),
    )
    return ok(data)
