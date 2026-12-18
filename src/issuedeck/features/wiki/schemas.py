"""Pydantic DTOs for wiki pages."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

WikiPageStage = Literal["draft", "final", "wontfix"]

MAX_BODY_LENGTH = 500000


class PutWikiPageRequest(BaseModel):
    body: str = Field(max_length=MAX_BODY_LENGTH)
    stage: WikiPageStage = "draft"
    title: str | None = Field(default=None, max_length=160)
    source: str = Field(default="agent_sync", min_length=1, max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)
    agent_name: str = Field(min_length=1, max_length=128)


class WikiPageSummary(BaseModel):
    id: int
    project_key: str
    local_id: str
    title: str
    stage: str
    source: str
    revision: int
    agent_name: str
    item_title: str | None = None
    created_at: str
    updated_at: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class WikiPageOut(WikiPageSummary):
    body: str


class WikiPageListResponse(BaseModel):
    pages: list[WikiPageSummary]
    next_cursor: str | None = None
    limit: int


class WikiPageRevisionOut(BaseModel):
    id: int
    page_id: int
    revision: int
    body: str
    stage: str
    agent_name: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class WikiPageRevisionsResponse(BaseModel):
    revisions: list[WikiPageRevisionOut]
    limit: int


class WikiPageUpsertOut(BaseModel):
    page: WikiPageOut
    changed: bool


class WikiPageDeleteOut(BaseModel):
    local_id: str
    revisions_deleted: int
