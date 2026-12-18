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
from issuedeck.features.items.models import Base
from issuedeck.features.items.routes import router as items_router
from issuedeck.features.wiki.routes import router as wiki_router


def _registry():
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
                statuses={
                    "proposed": StatusConfig(label="P"),
                },
                branches=[BranchConfig(key="main", label="Main")],
            ),
        },
    )


@pytest.fixture
async def client():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    app = FastAPI()
    app.state.registry = _registry()
    app.state.session_factory = Session
    install_error_handlers(app)
    app.include_router(items_router)
    app.include_router(wiki_router)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as c:
        yield c
    await engine.dispose()


async def _create_item(client, project="test"):
    r = await client.post(
        f"/api/v1/projects/{project}/items",
        json={"kind": "feature", "title": "Wiki host item"},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_wiki_put_creates_and_reads(client):
    await _create_item(client)
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "# Plan\n\nDo the thing.", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["changed"] is True
    assert data["page"]["revision"] == 1
    assert data["page"]["title"] == "Plan"
    assert data["page"]["stage"] == "draft"
    assert data["page"]["source"] == "agent_sync"
    assert data["page"]["body"] == "# Plan\n\nDo the thing."

    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-0001")
    assert r.status_code == 200, r.text
    assert r.json()["body"] == "# Plan\n\nDo the thing."
    assert r.json()["revision"] == 1


async def test_wiki_put_same_content_is_noop(client):
    await _create_item(client)
    payload = {"body": "# Plan\n\nDo the thing.", "agent_name": "codex"}
    r = await client.put("/api/v1/projects/test/wiki/pages/FEAT-0001", json=payload)
    assert r.json()["changed"] is True

    r = await client.put("/api/v1/projects/test/wiki/pages/FEAT-0001", json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is False
    assert r.json()["page"]["revision"] == 1

    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-0001/revisions")
    assert len(r.json()["revisions"]) == 1


async def test_wiki_put_changed_body_bumps_revision(client):
    await _create_item(client)
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "# Plan", "agent_name": "codex"},
    )
    assert r.json()["page"]["revision"] == 1

    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "# Plan\n\nUpdated.", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is True
    assert r.json()["page"]["revision"] == 2


async def test_wiki_stage_only_change_creates_revision(client):
    await _create_item(client)
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "# Plan", "agent_name": "codex"},
    )
    assert r.json()["page"]["revision"] == 1

    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "# Plan", "stage": "final", "agent_name": "codex"},
    )
    assert r.json()["changed"] is True
    assert r.json()["page"]["revision"] == 2
    assert r.json()["page"]["stage"] == "final"

    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-0001/revisions")
    stages = [rev["stage"] for rev in r.json()["revisions"]]
    assert stages == ["final", "draft"]


async def test_wiki_get_missing_item_404(client):
    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-9999")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "wiki_page_not_found"

    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-9999",
        json={"body": "x", "agent_name": "codex"},
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "item_not_found"


async def test_wiki_foreign_project_404(client):
    r = await client.put(
        "/api/v1/projects/nowhere/wiki/pages/FEAT-0001",
        json={"body": "x", "agent_name": "codex"},
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "project_not_found"

    r = await client.get("/api/v1/projects/nowhere/wiki/pages")
    assert r.status_code == 404


async def test_wiki_delete_missing_page_404(client):
    await _create_item(client)
    r = await client.delete("/api/v1/projects/test/wiki/pages/FEAT-0001")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "wiki_page_not_found"


async def test_wiki_revisions_newest_first(client):
    await _create_item(client)
    for body in ("v1", "v2", "v3"):
        r = await client.put(
            "/api/v1/projects/test/wiki/pages/FEAT-0001",
            json={"body": body, "agent_name": "codex"},
        )
        assert r.status_code == 200, r.text

    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-0001/revisions")
    assert r.status_code == 200, r.text
    revs = r.json()["revisions"]
    assert [rev["revision"] for rev in revs] == [3, 2, 1]
    assert [rev["body"] for rev in revs] == ["v3", "v2", "v1"]


async def test_wiki_list_filters_and_cursor(client):
    await _create_item(client)
    await _create_item(client)  # FEAT-0002
    r = await client.post(
        "/api/v1/projects/other/items",
        json={"kind": "task", "title": "Other task"},
    )
    assert r.status_code == 201, r.text

    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "one", "stage": "final", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0002",
        json={"body": "two", "stage": "draft", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    r = await client.put(
        "/api/v1/projects/other/wiki/pages/TASK-0001",
        json={"body": "other project page", "stage": "draft", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text

    r = await client.get("/api/v1/projects/test/wiki/pages")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["limit"] == 50
    assert [p["local_id"] for p in data["pages"]] == ["FEAT-0002", "FEAT-0001"]
    assert data["pages"][0]["item_title"] == "Wiki host item"

    r = await client.get("/api/v1/projects/test/wiki/pages?stage=draft")
    assert [p["local_id"] for p in r.json()["pages"]] == ["FEAT-0002"]

    r = await client.get("/api/v1/projects/test/wiki/pages?stage=draft&stage=final")
    assert len(r.json()["pages"]) == 2

    r = await client.get("/api/v1/projects/test/wiki/pages?local_id=FEAT-0001")
    assert [p["local_id"] for p in r.json()["pages"]] == ["FEAT-0001"]

    r = await client.get("/api/v1/projects/test/wiki/pages?limit=1")
    data = r.json()
    assert len(data["pages"]) == 1
    assert data["pages"][0]["local_id"] == "FEAT-0002"
    assert data["next_cursor"] is not None

    r = await client.get(
        "/api/v1/projects/test/wiki/pages?limit=1"
        f"&after={data['next_cursor']}"
    )
    assert r.status_code == 200, r.text
    assert [p["local_id"] for p in r.json()["pages"]] == ["FEAT-0001"]
    assert r.json()["next_cursor"] is None


async def test_wiki_events_recorded_on_item(client):
    await _create_item(client)
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "v1", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "v2", "stage": "final", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text

    r = await client.get("/api/v1/projects/test/items/FEAT-0001")
    assert r.status_code == 200, r.text
    events = r.json()["events"]
    saved = [e for e in events if e["event_type"] == "wiki_page_saved"]
    assert len(saved) == 2
    assert saved[0]["metadata"]["revision"] == 2
    assert saved[0]["metadata"]["stage"] == "final"
    assert saved[1]["metadata"]["revision"] == 1


async def test_wiki_delete_then_recreate(client):
    await _create_item(client)
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "v1", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "v2", "agent_name": "codex"},
    )
    assert r.json()["page"]["revision"] == 2

    r = await client.delete("/api/v1/projects/test/wiki/pages/FEAT-0001")
    assert r.status_code == 200, r.text
    assert r.json() == {"local_id": "FEAT-0001", "revisions_deleted": 2}

    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-0001")
    assert r.status_code == 404

    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "fresh", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["page"]["revision"] == 1

    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-0001/revisions")
    assert [rev["revision"] for rev in r.json()["revisions"]] == [1]

    r = await client.get("/api/v1/projects/test/items/FEAT-0001")
    deleted = [
        e for e in r.json()["events"] if e["event_type"] == "wiki_page_deleted"
    ]
    assert len(deleted) == 1


async def test_wiki_survives_soft_deleted_item(client):
    await _create_item(client)
    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "v1", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text

    r = await client.delete("/api/v1/projects/test/items/FEAT-0001")
    assert r.status_code == 204, r.text

    r = await client.get("/api/v1/projects/test/wiki/pages/FEAT-0001")
    assert r.status_code == 200, r.text
    assert r.json()["body"] == "v1"

    r = await client.put(
        "/api/v1/projects/test/wiki/pages/FEAT-0001",
        json={"body": "v2", "agent_name": "codex"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is True
    assert r.json()["page"]["revision"] == 2
