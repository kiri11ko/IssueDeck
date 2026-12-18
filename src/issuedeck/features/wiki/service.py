"""Business logic for wiki pages."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from issuedeck.core.config import ConfigRegistry
from issuedeck.core.errors import ItemNotFound, WikiPageNotFound
from issuedeck.core.pagination import decode_cursor, encode_cursor
from issuedeck.features.items.models import WikiPage, WikiPageRevision
from issuedeck.features.items.repo import ItemRepo
from issuedeck.features.wiki.repo import WikiPageRepo
from issuedeck.features.wiki.schemas import (
    PutWikiPageRequest,
    WikiPageDeleteOut,
    WikiPageListResponse,
    WikiPageOut,
    WikiPageRevisionOut,
    WikiPageRevisionsResponse,
    WikiPageSummary,
    WikiPageUpsertOut,
)


def _iso_now() -> str:
    return datetime.now(UTC).isoformat()


def _metadata_json(metadata: dict | None) -> str:
    return json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)


def _metadata(raw: str) -> dict:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"raw": raw}
    return value if isinstance(value, dict) else {"value": value}


class WikiPageService:
    def __init__(
        self,
        repo: WikiPageRepo,
        item_repo: ItemRepo,
        registry: ConfigRegistry,
        session: AsyncSession,
    ):
        self._repo = repo
        self._item_repo = item_repo
        self._registry = registry
        self._s = session

    async def upsert(
        self,
        project_key: str,
        local_id: str,
        req: PutWikiPageRequest,
    ) -> WikiPageUpsertOut:
        self._registry.project(project_key)  # 404 for a foreign project
        item = await self._item_repo.get_by_local_id(
            project_key, local_id, include_deleted=True,
        )
        if item is None:
            raise ItemNotFound(
                f"item {local_id} not found in project '{project_key}'",
                details={"project_key": project_key, "local_id": local_id},
            )

        now = _iso_now()
        page = await self._repo.get(project_key, local_id)
        if page is None:
            title = self._resolve_title(req.title, req.body, None, item.title)
            page = await self._repo.insert_page(
                project_key=project_key,
                item_pk=item.pk,
                local_id=local_id,
                title=title,
                body=req.body,
                stage=req.stage,
                source=req.source,
                metadata_json=_metadata_json(req.metadata),
                revision=1,
                agent_name=req.agent_name,
                created_at=now,
            )
            await self._repo.insert_revision(
                page_id=page.id,
                revision=1,
                body=req.body,
                stage=req.stage,
                agent_name=req.agent_name,
                metadata_json=_metadata_json(req.metadata),
                created_at=now,
            )
            changed = True
        elif page.body == req.body and page.stage == req.stage:
            # Full no-op: identical content and stage — no revision, no
            # timeline event, no updated_at churn.
            return WikiPageUpsertOut(page=self._to_out(page), changed=False)
        else:
            title = self._resolve_title(req.title, req.body, page.title, item.title)
            page.revision += 1
            page.title = title
            page.body = req.body
            page.stage = req.stage
            page.source = req.source
            page.metadata_json = _metadata_json(req.metadata)
            page.agent_name = req.agent_name
            page.item_pk = item.pk
            page.updated_at = now
            await self._repo.insert_revision(
                page_id=page.id,
                revision=page.revision,
                body=req.body,
                stage=req.stage,
                agent_name=req.agent_name,
                metadata_json=_metadata_json(req.metadata),
                created_at=now,
            )
            changed = True

        await self._item_repo.add_event(
            item_pk=item.pk,
            event_type="wiki_page_saved",
            actor_type="agent",
            actor_name=req.agent_name,
            body=f"Wiki page saved: stage {req.stage}, revision {page.revision}",
            metadata_json=_metadata_json({
                "stage": req.stage,
                "revision": page.revision,
                "source": req.source,
            }),
            created_at=now,
        )
        item.updated_at = now
        await self._s.commit()
        refreshed = await self._repo.get(project_key, local_id)
        return WikiPageUpsertOut(page=self._to_out(refreshed), changed=changed)

    async def get(self, project_key: str, local_id: str) -> WikiPageOut:
        self._registry.project(project_key)
        page = await self._load_page(project_key, local_id)
        return self._to_out(page)

    async def list_pages(
        self,
        project_key: str,
        *,
        stages: list[str] | None = None,
        local_id: str | None = None,
        query: str | None = None,
        limit: int = 50,
        after: str | None = None,
    ) -> WikiPageListResponse:
        self._registry.project(project_key)
        limit = max(1, min(limit, 200))
        after_ts, after_pk = (None, None)
        if after:
            c = decode_cursor(after)
            after_ts, after_pk = c.updated_at, c.pk
        rows = await self._repo.list_pages(
            project_key,
            stages=stages,
            local_id=local_id,
            query=query,
            limit=limit + 1,
            after_updated_at=after_ts,
            after_pk=after_pk,
        )
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = (
            encode_cursor(rows[-1].updated_at, rows[-1].id) if has_more else None
        )
        return WikiPageListResponse(
            pages=[self._to_summary(row) for row in rows],
            next_cursor=next_cursor,
            limit=limit,
        )

    async def recent_pages(
        self, *, limit: int = 10,
    ) -> list[WikiPageSummary]:
        """Newest pages across all projects, for the dashboard home card."""
        rows = await self._repo.recent_pages(limit)
        return [self._to_summary(row) for row in rows]

    async def get_revision(
        self, project_key: str, local_id: str, revision: int,
    ) -> WikiPageRevisionOut:
        self._registry.project(project_key)
        page = await self._load_page(project_key, local_id)
        row = await self._repo.get_revision(page.id, revision)
        if row is None:
            raise WikiPageNotFound(
                f"wiki revision {revision} of page {local_id} not found "
                f"in project '{project_key}'",
                details={
                    "project_key": project_key,
                    "local_id": local_id,
                    "revision": revision,
                },
            )
        return self._to_revision(row)

    async def list_revisions(
        self, project_key: str, local_id: str, *, limit: int = 100,
    ) -> WikiPageRevisionsResponse:
        self._registry.project(project_key)
        limit = max(1, min(limit, 200))
        page = await self._load_page(project_key, local_id)
        rows = await self._repo.list_revisions(page.id, limit=limit)
        return WikiPageRevisionsResponse(
            revisions=[self._to_revision(row) for row in rows],
            limit=limit,
        )

    async def delete(
        self, project_key: str, local_id: str,
    ) -> WikiPageDeleteOut:
        self._registry.project(project_key)
        page = await self._load_page(project_key, local_id)
        now = _iso_now()
        revisions_deleted = len(page.revisions)
        agent_name = page.agent_name
        item = await self._item_repo.get_by_local_id(
            project_key, local_id, include_deleted=True,
        )
        await self._repo.delete(page)
        if item is not None:
            await self._item_repo.add_event(
                item_pk=item.pk,
                event_type="wiki_page_deleted",
                actor_type="agent",
                actor_name=agent_name,
                body=f"Wiki page deleted, {revisions_deleted} revisions removed",
                metadata_json=_metadata_json({
                    "stage": page.stage,
                    "revision": page.revision,
                }),
                created_at=now,
            )
            item.updated_at = now
        await self._s.commit()
        return WikiPageDeleteOut(local_id=local_id, revisions_deleted=revisions_deleted)

    async def _load_page(self, project_key: str, local_id: str) -> WikiPage:
        page = await self._repo.get(project_key, local_id)
        if page is None:
            raise WikiPageNotFound(
                f"wiki page {local_id} not found in project '{project_key}'",
                details={"project_key": project_key, "local_id": local_id},
            )
        return page

    def _resolve_title(
        self,
        req_title: str | None,
        body: str,
        previous_title: str | None,
        fallback: str,
    ) -> str:
        if req_title is not None and req_title.strip():
            return req_title.strip()
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped.startswith("#"):
                continue
            heading = stripped.lstrip("#").strip()
            if heading:
                return heading
        if previous_title:
            return previous_title
        return fallback

    def _to_summary(self, page: WikiPage) -> WikiPageSummary:
        item = page.item
        return WikiPageSummary(
            id=page.id,
            project_key=page.project_key,
            local_id=page.local_id,
            title=page.title,
            stage=page.stage,
            source=page.source,
            revision=page.revision,
            agent_name=page.agent_name,
            item_title=item.title if item is not None else None,
            created_at=page.created_at,
            updated_at=page.updated_at,
            metadata=_metadata(page.metadata_json),
        )

    def _to_out(self, page: WikiPage | None) -> WikiPageOut:
        if page is None:
            raise WikiPageNotFound("wiki page not found")
        summary = self._to_summary(page)
        return WikiPageOut(**summary.model_dump(), body=page.body)

    def _to_revision(self, row: WikiPageRevision) -> WikiPageRevisionOut:
        return WikiPageRevisionOut(
            id=row.id,
            page_id=row.page_id,
            revision=row.revision,
            body=row.body,
            stage=row.stage,
            agent_name=row.agent_name,
            metadata=_metadata(row.metadata_json),
            created_at=row.created_at,
        )
