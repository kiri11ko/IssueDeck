import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from issuedeck.core.config import (
    BranchConfig,
    ConfigRegistry,
    KindConfig,
    ProjectConfig,
    ServerConfig,
    StatusConfig,
)
from issuedeck.core.errors import (
    ItemNotFound,
    ProjectNotFound,
    WikiPageNotFound,
)
from issuedeck.features.items.models import Base
from issuedeck.features.items.repo import ItemRepo
from issuedeck.features.items.schemas import CreateItemRequest
from issuedeck.features.items.service import ItemService
from issuedeck.features.wiki.repo import WikiPageRepo
from issuedeck.features.wiki.schemas import PutWikiPageRequest
from issuedeck.features.wiki.service import WikiPageService


def _registry() -> ConfigRegistry:
    return ConfigRegistry(
        server=ServerConfig(api_token="t"),
        projects={
            "test": ProjectConfig(
                key="test",
                name="Test",
                kinds={"feature": KindConfig(label="Feature", prefix="FEAT")},
                statuses={
                    "proposed": StatusConfig(label="P"),
                    "in_progress": StatusConfig(label="I"),
                    "done": StatusConfig(label="D", terminal=True, requires_ship=True),
                },
                branches=[BranchConfig(key="main", label="Main")],
            ),
            "other": ProjectConfig(
                key="other",
                name="Other",
                kinds={"task": KindConfig(label="Task", prefix="TASK")},
                statuses={"proposed": StatusConfig(label="P")},
                branches=[BranchConfig(key="main", label="Main")],
            ),
        },
    )


@pytest.fixture
async def services():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    async with Session() as s:
        registry = _registry()
        yield (
            ItemService(ItemRepo(s), registry, s),
            WikiPageService(WikiPageRepo(s), ItemRepo(s), registry, s),
        )
    await engine.dispose()


async def test_upsert_full_lifecycle_and_noop(services):
    items, wiki = services
    item = await items.create(
        "test", CreateItemRequest(kind="feature", title="Wiki host"),
    )

    out = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(body="# Plan\n\nFirst draft.", agent_name="codex"),
    )
    assert out.changed is True
    assert out.page.revision == 1
    assert out.page.title == "Plan"
    assert out.page.stage == "draft"
    assert out.page.source == "agent_sync"

    unchanged = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(body="# Plan\n\nFirst draft.", agent_name="codex"),
    )
    assert unchanged.changed is False
    assert unchanged.page.revision == 1
    assert unchanged.page.updated_at == out.page.updated_at

    bumped = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(
            body="# Plan\n\nSecond draft.", stage="final", agent_name="codex",
        ),
    )
    assert bumped.changed is True
    assert bumped.page.revision == 2
    assert bumped.page.stage == "final"

    revs = await wiki.list_revisions("test", item.local_id)
    assert [r.revision for r in revs.revisions] == [2, 1]
    assert revs.revisions[0].stage == "final"

    deleted = await wiki.delete("test", item.local_id)
    assert deleted.revisions_deleted == 2
    with pytest.raises(WikiPageNotFound):
        await wiki.get("test", item.local_id)

    fresh = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(body="new page", agent_name="codex"),
    )
    assert fresh.page.revision == 1


async def test_title_resolution_order(services):
    items, wiki = services
    item = await items.create(
        "test", CreateItemRequest(kind="feature", title="Fallback title"),
    )

    # Request title wins over body heading.
    out = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(
            body="# Body heading", title="Explicit title", agent_name="codex",
        ),
    )
    assert out.page.title == "Explicit title"

    # Body heading wins over previous title when no request title.
    out = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(body="## New heading", agent_name="codex"),
    )
    assert out.page.title == "New heading"

    # No heading and no request title keeps the previous title.
    out = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(body="plain text", agent_name="codex"),
    )
    assert out.page.title == "New heading"

    # Fresh page with no heading and no title falls back to the item title.
    item2 = await items.create(
        "test", CreateItemRequest(kind="feature", title="Second fallback"),
    )
    out = await wiki.upsert(
        "test", item2.local_id,
        PutWikiPageRequest(body="plain text", agent_name="codex"),
    )
    assert out.page.title == "Second fallback"


async def test_not_found_errors(services):
    items, wiki = services
    item = await items.create(
        "test", CreateItemRequest(kind="feature", title="Host"),
    )

    with pytest.raises(ProjectNotFound):
        await wiki.upsert(
            "nowhere", item.local_id,
            PutWikiPageRequest(body="x", agent_name="codex"),
        )
    with pytest.raises(ItemNotFound):
        await wiki.upsert(
            "test", "FEAT-9999",
            PutWikiPageRequest(body="x", agent_name="codex"),
        )
    with pytest.raises(WikiPageNotFound):
        await wiki.get("test", "FEAT-9999")
    with pytest.raises(WikiPageNotFound):
        await wiki.delete("test", "FEAT-9999")
    with pytest.raises(WikiPageNotFound):
        await wiki.list_revisions("test", "FEAT-9999")


async def test_soft_deleted_item_keeps_page_writable(services):
    items, wiki = services
    item = await items.create(
        "test", CreateItemRequest(kind="feature", title="Doomed"),
    )
    await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(body="v1", agent_name="codex"),
    )
    await items.soft_delete("test", item.local_id, reason="scratch")

    page = await wiki.get("test", item.local_id)
    assert page.body == "v1"
    assert page.item_title == "Doomed"

    out = await wiki.upsert(
        "test", item.local_id,
        PutWikiPageRequest(body="v2", agent_name="codex"),
    )
    assert out.changed is True
    assert out.page.revision == 2
