"""wiki pages (kiri11ko fork)

Revision ID: 0007_kl_wiki
Revises: 0006
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_kl_wiki"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wiki_pages",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("project_key", sa.String(128), nullable=False),
        sa.Column(
            "item_pk",
            sa.Integer,
            sa.ForeignKey("items.pk", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("local_id", sa.String(64), nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False, server_default=""),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("metadata_json", sa.Text, nullable=False, server_default="{}"),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("agent_name", sa.String(128), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint(
            "project_key", "local_id", name="uq_wiki_pages_project_local",
        ),
    )
    op.create_index(
        "ix_wiki_pages_project_stage_updated",
        "wiki_pages",
        ["project_key", "stage", "updated_at"],
    )
    op.create_index("ix_wiki_pages_item", "wiki_pages", ["item_pk"])

    op.create_table(
        "wiki_page_revisions",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column(
            "page_id",
            sa.Integer,
            sa.ForeignKey("wiki_pages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("agent_name", sa.String(128), nullable=False),
        sa.Column("metadata_json", sa.Text, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint(
            "page_id", "revision", name="uq_wiki_page_revisions_page_rev",
        ),
    )
    op.create_index(
        "ix_wiki_page_revisions_page_created",
        "wiki_page_revisions",
        ["page_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_wiki_page_revisions_page_created",
        table_name="wiki_page_revisions",
    )
    op.drop_table("wiki_page_revisions")
    op.drop_index("ix_wiki_pages_item", table_name="wiki_pages")
    op.drop_index(
        "ix_wiki_pages_project_stage_updated",
        table_name="wiki_pages",
    )
    op.drop_table("wiki_pages")
