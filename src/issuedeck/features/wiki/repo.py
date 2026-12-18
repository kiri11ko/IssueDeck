"""Data access for wiki pages."""

from __future__ import annotations

from sqlalchemy import or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from issuedeck.features.items.models import WikiPage, WikiPageRevision


class WikiPageRepo:
    def __init__(self, session: AsyncSession):
        self._s = session

    async def get(self, project_key: str, local_id: str) -> WikiPage | None:
        stmt = (
            select(WikiPage)
            .where(
                WikiPage.project_key == project_key,
                WikiPage.local_id == local_id,
            )
            .execution_options(populate_existing=True)
            .options(
                selectinload(WikiPage.item),
                selectinload(WikiPage.revisions),
            )
        )
        return (await self._s.execute(stmt)).scalar_one_or_none()

    async def insert_page(
        self,
        *,
        project_key: str,
        item_pk: int | None,
        local_id: str,
        title: str,
        body: str,
        stage: str,
        source: str,
        metadata_json: str,
        revision: int,
        agent_name: str,
        created_at: str,
    ) -> WikiPage:
        page = WikiPage(
            project_key=project_key,
            item_pk=item_pk,
            local_id=local_id,
            title=title,
            body=body,
            stage=stage,
            source=source,
            metadata_json=metadata_json,
            revision=revision,
            agent_name=agent_name,
            created_at=created_at,
            updated_at=created_at,
        )
        self._s.add(page)
        await self._s.flush()
        return page

    async def insert_revision(
        self,
        *,
        page_id: int,
        revision: int,
        body: str,
        stage: str,
        agent_name: str,
        metadata_json: str,
        created_at: str,
    ) -> WikiPageRevision:
        row = WikiPageRevision(
            page_id=page_id,
            revision=revision,
            body=body,
            stage=stage,
            agent_name=agent_name,
            metadata_json=metadata_json,
            created_at=created_at,
        )
        self._s.add(row)
        await self._s.flush()
        return row

    async def list_pages(
        self,
        project_key: str,
        *,
        stages: list[str] | None = None,
        local_id: str | None = None,
        query: str | None = None,
        limit: int = 50,
        after_updated_at: str | None = None,
        after_pk: int | None = None,
    ) -> list[WikiPage]:
        stmt = select(WikiPage).where(WikiPage.project_key == project_key)
        if stages:
            stmt = stmt.where(WikiPage.stage.in_(stages))
        if local_id:
            stmt = stmt.where(WikiPage.local_id == local_id)
        if query:
            like = f"%{query}%"
            stmt = stmt.where(
                or_(
                    WikiPage.local_id.ilike(like),
                    WikiPage.title.ilike(like),
                )
            )
        if after_updated_at is not None and after_pk is not None:
            stmt = stmt.where(
                tuple_(WikiPage.updated_at, WikiPage.id)
                < (after_updated_at, after_pk)
            )
        stmt = (
            stmt
            .execution_options(populate_existing=True)
            .options(
                selectinload(WikiPage.item),
                selectinload(WikiPage.revisions),
            )
            .order_by(WikiPage.updated_at.desc(), WikiPage.id.desc())
            .limit(limit)
        )
        return list((await self._s.execute(stmt)).scalars().all())

    async def recent_pages(self, limit: int = 10) -> list[WikiPage]:
        """Newest pages across all projects, for the dashboard home card."""
        stmt = (
            select(WikiPage)
            .execution_options(populate_existing=True)
            .options(selectinload(WikiPage.item))
            .order_by(WikiPage.updated_at.desc(), WikiPage.id.desc())
            .limit(limit)
        )
        return list((await self._s.execute(stmt)).scalars().all())

    async def get_revision(
        self, page_id: int, revision: int,
    ) -> WikiPageRevision | None:
        stmt = select(WikiPageRevision).where(
            WikiPageRevision.page_id == page_id,
            WikiPageRevision.revision == revision,
        )
        return (await self._s.execute(stmt)).scalar_one_or_none()

    async def list_revisions(
        self, page_id: int, *, limit: int = 100,
    ) -> list[WikiPageRevision]:
        stmt = (
            select(WikiPageRevision)
            .where(WikiPageRevision.page_id == page_id)
            .order_by(
                WikiPageRevision.revision.desc(),
                WikiPageRevision.id.desc(),
            )
            .limit(limit)
        )
        return list((await self._s.execute(stmt)).scalars().all())

    async def delete(self, page: WikiPage) -> None:
        # ORM delete so the revision cascade runs even though the SQLite test
        # engine does not enforce PRAGMA foreign_keys.
        await self._s.delete(page)
        await self._s.flush()
