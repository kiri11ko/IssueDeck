from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def _alembic_config(db_path: Path) -> Config:
    cfg = Config(str(Path.cwd() / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def test_upgrade_head_creates_all_tables(tmp_path):
    db = tmp_path / "t.db"
    command.upgrade(_alembic_config(db), "head")

    engine = create_engine(f"sqlite:///{db}")
    names = set(inspect(engine).get_table_names())
    expected = {
        "items", "item_tags", "item_applies_to",
        "ship_records", "ship_commits", "item_relationships", "item_events",
        "item_external_links", "work_sessions", "work_session_updates",
        "import_batches",
        "wiki_pages", "wiki_page_revisions",
        "items_fts", "alembic_version",
    }
    assert expected.issubset(names)
    item_columns = {column["name"] for column in inspect(engine).get_columns("items")}
    assert "custom_fields_json" in item_columns


def test_fts5_triggers_sync_on_insert(tmp_path):
    db = tmp_path / "t.db"
    command.upgrade(_alembic_config(db), "head")
    engine = create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO items (project_key, local_id, kind, status, title, "
            "body, custom_fields_json, created_at, updated_at) VALUES "
            "('p', 'FEAT-0001', 'feature', 'proposed', 'hello world',"
            " 'some body text', '{}', 't', 't')"
        ))
        hits = conn.execute(text(
            "SELECT rowid FROM items_fts WHERE items_fts MATCH 'hello'"
        )).scalars().all()
    assert len(hits) == 1


def test_downgrade_drops_tables(tmp_path):
    db = tmp_path / "t.db"
    cfg = _alembic_config(db)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    engine = create_engine(f"sqlite:///{db}")
    names = set(inspect(engine).get_table_names())
    assert "items" not in names


def test_upgrade_head_creates_wiki_tables(tmp_path):
    db = tmp_path / "t.db"
    command.upgrade(_alembic_config(db), "head")

    engine = create_engine(f"sqlite:///{db}")
    insp = inspect(engine)
    names = set(insp.get_table_names())
    assert {"wiki_pages", "wiki_page_revisions"}.issubset(names)
    page_columns = {column["name"] for column in insp.get_columns("wiki_pages")}
    assert {
        "project_key", "item_pk", "local_id", "title", "body", "stage",
        "source", "metadata_json", "revision", "agent_name",
        "created_at", "updated_at",
    }.issubset(page_columns)


def test_wiki_downgrade_to_0006_drops_wiki_only(tmp_path):
    db = tmp_path / "t.db"
    cfg = _alembic_config(db)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0006")

    engine = create_engine(f"sqlite:///{db}")
    names = set(inspect(engine).get_table_names())
    assert "wiki_pages" not in names
    assert "wiki_page_revisions" not in names
    assert {"items", "work_sessions", "import_batches"}.issubset(names)


def test_wiki_downgrade_preserves_existing_rows(tmp_path):
    db = tmp_path / "t.db"
    cfg = _alembic_config(db)
    command.upgrade(cfg, "head")

    # Populate items, work sessions, and a wiki page with raw SQL, the same
    # way test_fts5_triggers_sync_on_insert does.
    engine = create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO items (project_key, local_id, kind, status, title, "
            "body, custom_fields_json, created_at, updated_at) VALUES "
            "('p', 'FEAT-0001', 'feature', 'proposed', 'hello world',"
            " 'some body text', '{}', 't', 't')"
        ))
        item_pk = conn.execute(
            text("SELECT pk FROM items WHERE local_id = 'FEAT-0001'")
        ).scalar_one()
        conn.execute(text(
            "INSERT INTO work_sessions (project_key, item_pk, agent_name, "
            "status, goal, summary, started_at, updated_at, metadata_json) "
            "VALUES ('p', :item_pk, 'codex', 'active', 'goal', '',"
            " 't', 't', '{}')"
        ), {"item_pk": item_pk})
        conn.execute(text(
            "INSERT INTO wiki_pages (project_key, item_pk, local_id, title, "
            "body, stage, source, metadata_json, revision, agent_name, "
            "created_at, updated_at) VALUES "
            "('p', :item_pk, 'FEAT-0001', 'Hello', '# Hello', 'draft',"
            " 'agent_sync', '{}', 1, 'codex', 't', 't')"
        ), {"item_pk": item_pk})
    engine.dispose()

    command.downgrade(cfg, "0006")

    engine = create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        names = set(inspect(conn).get_table_names())
        assert "wiki_pages" not in names
        assert "wiki_page_revisions" not in names
        version = conn.execute(text("SELECT version_num FROM alembic_version"))
        assert version.scalar_one() == "0006"
        items = conn.execute(text("SELECT COUNT(*) FROM items")).scalar_one()
        assert items == 1
        sessions = conn.execute(
            text("SELECT COUNT(*) FROM work_sessions")
        ).scalar_one()
        assert sessions == 1
    engine.dispose()

    command.upgrade(cfg, "head")

    engine = create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        assert "wiki_pages" in set(inspect(conn).get_table_names())
        pages = conn.execute(text("SELECT COUNT(*) FROM wiki_pages")).scalar_one()
        assert pages == 0
        revisions = conn.execute(
            text("SELECT COUNT(*) FROM wiki_page_revisions")
        ).scalar_one()
        assert revisions == 0
    engine.dispose()
