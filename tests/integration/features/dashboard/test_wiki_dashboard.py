import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from issuedeck.core.config import (
    BranchConfig,
    ConfigRegistry,
    KindConfig,
    ProjectConfig,
    ServerConfig,
    StatusConfig,
)
from issuedeck.core.errors import install_error_handlers
from issuedeck.features.dashboard.routes import router as dashboard_router
from issuedeck.features.items.models import Base
from issuedeck.features.items.repo import ItemRepo
from issuedeck.features.items.schemas import CreateItemRequest
from issuedeck.features.items.service import ItemService
from issuedeck.features.wiki.repo import WikiPageRepo
from issuedeck.features.wiki.schemas import PutWikiPageRequest
from issuedeck.features.wiki.service import WikiPageService


@pytest.fixture
async def dashboard_client(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)
    registry = ConfigRegistry(
        server=ServerConfig(api_token="t", projects_dir=tmp_path),
        projects={"test": ProjectConfig(
            key="test",
            name="Test",
            kinds={"feature": KindConfig(label="Feature", prefix="FEAT")},
            statuses={
                "proposed": StatusConfig(label="Proposed"),
                "done": StatusConfig(label="Done", terminal=True),
            },
            branches=[BranchConfig(key="main", label="Main")],
        )},
    )
    async with Session() as session:
        svc = ItemService(ItemRepo(session), registry, session)
        await svc.create(
            "test",
            CreateItemRequest(kind="feature", title="With wiki", body="Body"),
        )
        await svc.create(
            "test",
            CreateItemRequest(kind="feature", title="Without wiki", body=""),
        )
        wiki_svc = WikiPageService(
            WikiPageRepo(session), ItemRepo(session), registry, session,
        )
        for n in (1, 2):
            await wiki_svc.upsert(
                "test",
                "FEAT-0001",
                PutWikiPageRequest(
                    body=f"# Plan v{n}\n\nSee [docs](https://example.test).",
                    stage="final" if n == 2 else "draft",
                    agent_name="tester",
                ),
            )

    app = FastAPI()
    app.state.registry = registry
    app.state.session_factory = Session
    install_error_handlers(app)
    app.include_router(dashboard_router)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client
    await engine.dispose()


async def test_item_detail_shows_wiki_block(dashboard_client):
    response = await dashboard_client.get("/dashboard/test/items/FEAT-0001")

    assert response.status_code == 200
    assert "wiki-md-source" in response.text
    assert "wiki-md-rendered" in response.text
    assert "Plan v2" in response.text
    assert "Final" in response.text
    # Last five revisions with links to the revision viewer
    assert "/wiki/revisions/2" in response.text
    assert "/wiki/revisions/1" in response.text
    assert "Revision history" in response.text
    # No pagination link when every revision is already shown
    assert "Show all" not in response.text


async def test_item_detail_wiki_links_open_in_new_tab(dashboard_client):
    response = await dashboard_client.get("/dashboard/test/items/FEAT-0001")
    # The client-side renderer assigns target=_blank; the script must ask for it
    assert "'wiki-md-rendered', blankLinks: true" in response.text
    assert "noopener noreferrer" in response.text


async def test_item_detail_without_wiki_page_is_calm(dashboard_client):
    response = await dashboard_client.get("/dashboard/test/items/FEAT-0002")

    assert response.status_code == 200
    assert "No wiki page for this item yet." in response.text
    assert 'id="wiki-md-source"' not in response.text


async def test_wiki_page_lists_pages(dashboard_client):
    response = await dashboard_client.get("/dashboard/test/wiki")

    assert response.status_code == 200
    # Title comes from the page markdown heading, not the item title
    assert "Plan v2" in response.text
    assert "/dashboard/test/items/FEAT-0001" in response.text
    # Items without a wiki page are not listed
    assert "Without wiki" not in response.text


async def test_wiki_page_filters_by_stage(dashboard_client):
    response = await dashboard_client.get("/dashboard/test/wiki?stage=final")

    assert response.status_code == 200
    assert "Plan v2" in response.text

    response = await dashboard_client.get("/dashboard/test/wiki?stage=draft")
    assert response.status_code == 200
    assert "Plan v2" not in response.text
    assert "No pages match the current filters." in response.text


async def test_wiki_page_search(dashboard_client):
    response = await dashboard_client.get("/dashboard/test/wiki?q=plan")

    assert response.status_code == 200
    assert "Plan v2" in response.text

    response = await dashboard_client.get("/dashboard/test/wiki?q=zzz-nope")
    assert response.status_code == 200
    assert "No pages match the current filters." in response.text


async def test_wiki_page_htmx_partial(dashboard_client):
    response = await dashboard_client.get(
        "/dashboard/test/wiki", headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert "<table" in response.text
    assert "<html" not in response.text.lower()


async def test_home_shows_recent_wiki_block(dashboard_client):
    response = await dashboard_client.get("/dashboard/test")

    assert response.status_code == 200
    assert "Wiki" in response.text
    assert "/dashboard/test/items/FEAT-0001" in response.text


async def test_wiki_revisions_page(dashboard_client):
    response = await dashboard_client.get(
        "/dashboard/test/items/FEAT-0001/wiki/revisions",
    )

    assert response.status_code == 200
    assert "/wiki/revisions/2" in response.text
    assert "/wiki/revisions/1" in response.text


async def test_wiki_revision_page(dashboard_client):
    response = await dashboard_client.get(
        "/dashboard/test/items/FEAT-0001/wiki/revisions/1",
    )

    assert response.status_code == 200
    assert "Plan v1" in response.text
    assert "View revision 1" in response.text


async def test_wiki_revision_missing_is_404(dashboard_client):
    response = await dashboard_client.get(
        "/dashboard/test/items/FEAT-0001/wiki/revisions/99",
    )

    assert response.status_code == 404


async def test_wiki_dashboard_routes_reject_post(dashboard_client):
    for url in (
        "/dashboard/test/wiki",
        "/dashboard/test/items/FEAT-0001/wiki/revisions",
        "/dashboard/test/items/FEAT-0001/wiki/revisions/1",
    ):
        response = await dashboard_client.post(url)
        assert response.status_code == 405, url
