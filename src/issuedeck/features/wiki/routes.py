"""FastAPI router for wiki pages."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from issuedeck.features.items.repo import ItemRepo
from issuedeck.features.wiki.repo import WikiPageRepo
from issuedeck.features.wiki.schemas import (
    PutWikiPageRequest,
    WikiPageDeleteOut,
    WikiPageListResponse,
    WikiPageOut,
    WikiPageRevisionsResponse,
    WikiPageUpsertOut,
)
from issuedeck.features.wiki.service import WikiPageService

router = APIRouter(
    prefix="/api/v1/projects/{project_key}/wiki",
    tags=["wiki"],
)

STAGE_QUERY = Query(None, alias="stage")


def _service(request: Request):
    session_factory = request.app.state.session_factory
    registry = request.app.state.registry
    session = session_factory()
    return (
        WikiPageService(
            WikiPageRepo(session),
            ItemRepo(session),
            registry,
            session,
        ),
        session,
    )


@router.get("/pages", response_model=WikiPageListResponse)
async def list_wiki_pages(
    project_key: str,
    request: Request,
    stage: list[str] | None = STAGE_QUERY,
    local_id: str | None = None,
    limit: int = 50,
    after: str | None = None,
):
    svc, session = _service(request)
    try:
        return await svc.list_pages(
            project_key,
            stages=stage,
            local_id=local_id,
            limit=limit,
            after=after,
        )
    finally:
        await session.close()


@router.put("/pages/{local_id}", response_model=WikiPageUpsertOut)
async def put_wiki_page(
    project_key: str,
    local_id: str,
    req: PutWikiPageRequest,
    request: Request,
):
    svc, session = _service(request)
    try:
        return await svc.upsert(project_key, local_id, req)
    finally:
        await session.close()


@router.get("/pages/{local_id}", response_model=WikiPageOut)
async def get_wiki_page(
    project_key: str,
    local_id: str,
    request: Request,
):
    svc, session = _service(request)
    try:
        return await svc.get(project_key, local_id)
    finally:
        await session.close()


@router.get("/pages/{local_id}/revisions", response_model=WikiPageRevisionsResponse)
async def list_wiki_page_revisions(
    project_key: str,
    local_id: str,
    request: Request,
    limit: int = 100,
):
    svc, session = _service(request)
    try:
        return await svc.list_revisions(project_key, local_id, limit=limit)
    finally:
        await session.close()


@router.delete("/pages/{local_id}", response_model=WikiPageDeleteOut)
async def delete_wiki_page(
    project_key: str,
    local_id: str,
    request: Request,
):
    svc, session = _service(request)
    try:
        return await svc.delete(project_key, local_id)
    finally:
        await session.close()
