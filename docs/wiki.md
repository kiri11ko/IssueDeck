# Wiki Pages

Wiki pages (a kiri11ko fork feature) give every IssueDeck item a place to
store a long markdown document: an agent writes its report, design notes, or
handoff description next to the task instead of stuffing it into the item
body or losing it in chat. Each write is versioned, and the item activity
timeline records every save, so humans can follow the work from the item
they already watch.

One page exists per item: keyed by `(project_key, local_id)`, where
`local_id` is the item code (`FEAT-0001`) stored as a copy. Writing a page
does not change the item body or status; it only appends a timeline event
and bumps `updated_at` on the item.

## When To Use

- An agent needs to persist a long report (implementation notes, test
  results, a migration plan) that would clutter the item body.
- You want idempotent writes from repeated automation runs: uploading the
  same report twice creates no new revision.
- You want a durable, diff-friendly history of how a document evolved —
  every content or stage change is a new revision with author and timestamp.

## Data Model

- `wiki_pages` — one row per page: `project_key`, `local_id`, `title`,
  `body` (markdown, up to 500 000 characters), `stage`
  (`draft` / `final` / `wontfix`), `source` (who wrote it, default
  `agent_sync`), `metadata` (free-form JSON), `revision` (current revision
  number), `agent_name` (last author), timestamps. Unique constraint on
  `(project_key, local_id)`.
- `wiki_page_revisions` — immutable snapshots, one row per revision:
  body, stage, agent, metadata, timestamp. Unique per `(page_id, revision)`.
- `item_pk` is a soft reference to the item (`ON DELETE SET NULL`): soft
  item deletion does not touch the page, and the page remains readable and
  writable through the item code.
- The page title is resolved on each write: explicit request title, else the
  first markdown heading in the body, else the previous title, else the item
  title.

Migration: `0007_kl_wiki` (down revision `0006`). It creates both tables and
is fully reversible — see [Migration and Rollback](#migration-and-rollback).

## REST API

All routes live under `/api/v1/projects/{project_key}/wiki` and require the
same bearer token as the rest of the API: `read` scope for GET, `agent`
scope for PUT and DELETE.

Create or update a page (always responds 200 with `changed`):

```bash
curl -X PUT http://127.0.0.1:8765/api/v1/projects/example/wiki/pages/FEAT-0001 \
  -H "Authorization: Bearer issuedeck-local-token" \
  -H "Content-Type: application/json" \
  -d '{
    "body": "# Plan\n\nImplement wiki pages.",
    "stage": "draft",
    "agent_name": "codex"
  }'
```

Idempotency: repeating the same `body` and `stage` is a full no-op — the
response reports `"changed": false`, no revision and no timeline event are
written. Any body or stage change appends revision `previous + 1`, updates
the page, and writes a `wiki_page_saved` event with the new stage, revision,
and source in its metadata.

Read one page:

```bash
curl http://127.0.0.1:8765/api/v1/projects/example/wiki/pages/FEAT-0001 \
  -H "Authorization: Bearer issuedeck-local-token"
```

List pages with filters and cursor pagination (sorted by `updated_at`
descending; `next_cursor` is present only when more pages follow):

```bash
curl "http://127.0.0.1:8765/api/v1/projects/example/wiki/pages?stage=draft&limit=50" \
  -H "Authorization: Bearer issuedeck-local-token"
```

Revision history, newest first:

```bash
curl "http://127.0.0.1:8765/api/v1/projects/example/wiki/pages/FEAT-0001/revisions?limit=100" \
  -H "Authorization: Bearer issuedeck-local-token"
```

Delete a page (responds 200 with the number of removed revisions; the item
itself is untouched):

```bash
curl -X DELETE http://127.0.0.1:8765/api/v1/projects/example/wiki/pages/FEAT-0001 \
  -H "Authorization: Bearer issuedeck-local-token"
```

Deleting a page writes a `wiki_page_deleted` event to the item timeline (if
the item row still exists). Writing a page afterwards starts again at
revision 1.

## CLI Commands

The `issuedeck` CLI (kiri11ko fork of the CLI) wraps these routes:

```bash
issuedeck wiki-put --local-id FEAT-0001 --body-file report.md --stage final \
  --title "Implementation report"
issuedeck wiki-get --local-id FEAT-0001            # full JSON
issuedeck wiki-get --local-id FEAT-0001 --raw      # markdown only
issuedeck wiki-list --project-key klrtask --stage draft
issuedeck wiki-revisions --local-id FEAT-0001
issuedeck wiki-delete --local-id FEAT-0001
```

`wiki-put` prints the resulting `revision` and `changed` flag; the agent
name defaults to `ISSUEDECK_AGENT_NAME`.

## Dashboard (read-only)

The dashboard renders wiki pages for humans. It is strictly read-only —
editing still goes through REST or the CLI.

- **Item card** (`/dashboard/{project}/items/{id}`) — a Wiki card shows the
  current body (rendered markdown; links open in a new tab), the stage
  badge, the last update time, the current revision number, and the five
  most recent revisions with links to each. Items without a page show a
  single quiet line. The card is hidden for soft-deleted items.
- **Project wiki page** (`/dashboard/{project}/wiki`) — a table of all
  pages in the project (item code, title, stage, updated), filterable by
  stage checkboxes and a free-text query over local id and title, with
  cursor pagination. Sidebar gets a Wiki entry between Search and the
  imports.
- **Revision viewer** (`/dashboard/{project}/items/{id}/wiki/revisions`,
  and `.../revisions/{n}` for one revision) — full history and a single
  snapshot rendered like the card.
- **Home** — a Wiki card lists the ten most recently updated pages across
  all projects, each linking to the item card.

## Token Permissions

Wiki routes follow the standard API rules — no extra configuration:

- GET (page, list, revisions) requires a token with `read` scope.
- PUT and DELETE require a token with `agent` scope; read-only tokens get
  403.

## Migration and Rollback

The Docker image runs `alembic upgrade head` on start, so deploying the
`0.8.0-kl.2` image applies `0007_kl_wiki` automatically.

The `0.8.0-kl.3` image adds no migrations over `kl.2` — the dashboard wiki
tab is code and templates only. To roll back, point `ISSUEDECK_IMAGE` in
`.env` back at the previous image tag and run `docker compose up -d`; the
database stays untouched.

Two rollback paths, both verified by tests but neither executed on a live
database yet:

**Path A — schema downgrade, data kept:**

```bash
docker exec issuedeck uv run --no-dev alembic downgrade 0006
# then point ISSUEDECK_IMAGE back at ghcr.io/kiri11ko/issuedeck:0.8.0-kl.1
docker compose up -d
```

This drops only the two wiki tables; items, work sessions, and every other
table survive (covered by `test_wiki_downgrade_preserves_existing_rows`).

**Path B — restore a pre-deploy backup** (also restores any data written
between backup and rollback):

```bash
docker compose stop
gunzip -k tracker-<timestamp>.db.gz   # from the backup directory
# replace the SQLite file in the issuedeck-data volume, remove tracker.db-wal
# and tracker.db-shm, then start the previous image
docker compose up -d
```

Take a backup immediately before deploying
(`ISSUEDECK_BACKUP_DIR=$HOME/issuedeck/backups ./scripts/backup.sh`).

## Merging Upstream

When upstream IssueDeck ships its own wiki feature or reaches a schema
revision `0007` of its own, the fork must reconcile `0007_kl_wiki` before
rebase:

1. If upstream adds unrelated migrations numbered `0007+`, renumber the
   fork migration (e.g. `0010_kl_wiki`) and update `down_revision` so the
   chain stays linear.
2. If upstream adds its own wiki pages, decide on one canonical schema and
   write a data-migration copying rows across; do not keep both.
3. The fork tables are self-contained (no triggers, no FTS): dropping and
   recreating them is safe as long as page contents are exported first
   (`GET /wiki/pages` per project).

## Not Included

- No diff rendering between revisions (bodies are stored verbatim).
- No per-project page templates or front matter parsing.
- No FTS indexing of page bodies (item search does not cover wiki content).
