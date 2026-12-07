# CLAUDE.md

This file gives AI coding agents (Claude Code, Codex, ZCode, Hermes, …) the context they need
to work in this repository.

## What Banyan is

Banyan is a self-hosted, agent-friendly social media manager: accounts, one-draft-many-platform
content, fill-then-confirm cross-posting, analytics, a material library, and MCP in both
directions (server and client). Read `docs/README.md` before touching anything; the design
docs are the source of truth for names, states and boundaries.

## Status

Roadmap P1 is done and accepted; **P2, P3, and P4 code implementation & dual-DB automated acceptance
are complete** (see `docs/12-路线图.md`). **Read `docs/交接.md` first**: it records every merged PR,
current test/CI baselines, settled design decisions, and remaining real-environment acceptance checks.

- **Shipped across P2** (migrations through `0013`, #25–#41): Electron desktop shell & PyInstaller
  sidecar (`desktop/`, 4-OS CI matrix green in `.github/workflows/desktop.yml`), Chromium MV3
  browser-extension channel (`extension/`, pure DOM fillers + 51 Vitest tests + CI), channels &
  publish-center UX, calendar & scheduling, material aspect-ratio cropping, change password, outbound
  webhooks, and audit log filters with publish `meta.job_id` cross-linking.
- **Shipped across P3** (migrations `0014`–`0017`, #42–#49): PostgreSQL production support with
  connection pooling, SQLite FTS5 + PostgreSQL `tsvector` full-text search (`0014`),
  `banyan db export` / `import` / `restore` and `banyan key rotate`, X Official API v2 & external
  community MCP client channels, encrypted per-account `account_credentials` (`0015`), health checks,
  `unknown` reconciliation, `auto_submit`, daily `account_snapshots` & collection flows + 3-step CSV
  import/rollback (`0016`), 5-dimension history analytics with private weak-ETag caching, rule-based
  topic suggestions, weekly reports (`0017`) with Monday scheduling & Markdown export, plus full web UI
  and SQLite/PostgreSQL `seed-demo` parity.
- **Shipped across P4** (migration `0018`, #50–#53): Banyan MCP server over `stdio` (`banyan mcp`,
  `BANYAN_TOKEN` env-only) and Streamable HTTP (`/mcp`, Bearer-only + `Origin` guard + token-bound
  `Mcp-Session-Id`), all 42 tools, 5 `banyan://` resources, and 2 prompts (`docs/08-MCP与Agent.md`),
  `agent_runs` audit tracing (`0018`) with argument redaction & 90-day retention, per-token
  sliding-window + DB-backed daily `confirm_publish` rate limiter (including batch count enforcement),
  `get_topic_context` & `list_tagsets`/`list_hooks`, bundled `skills/banyan-ops` skill, Web Agent Runs
  audit UI & MCP connection setup guide (`web/`), plus all 4 P4 dual-DB acceptance suites (REST/MCP
  route parity, E2E `stdio` + HTTP operational loop, REST/MCP/Desktop permission-gate equivalence
  matrix, and resources/prompts/rate-limit/security tests).
- **Remaining manual / real-environment checks**: live Chrome/Edge extension verification on X/Bilibili
  (plus logged-in Chrome probe for Xiaohongshu/Zhihu), real-machine signed/notarized desktop release,
  live X API / community MCP server smoke tests, and live external MCP client (Claude Code / Codex /
  Hermes) smoke runs with `skills/banyan-ops`.
- **Next milestone: P5** (on-demand extensions per `docs/12-路线图.md`: additional platforms, team
  collaboration, media helpers, and community skill packs).

## Commands

```bash
# Backend — SQLite by default, no external service needed
cd backend && uv sync
uv run banyan serve                      # API on http://127.0.0.1:8010, migrates first, worker in-process
BANYAN_WEB_DIR=../web/out uv run banyan serve   # the exported UI on the same port (after pnpm build)
uv run banyan worker                     # optional: separate worker process
uv run banyan db upgrade · db check · db backup · db restore   # migrate, status, SQLite snapshot & restore
uv run banyan db export · db import      # portable SQLite ↔ PostgreSQL full-database transfer
uv run banyan key rotate                 # re-encrypt stored secrets & credentials under a new key
uv run banyan create-admin --username … --email …  # first admin without the setup code (BANYAN_ADMIN_PASSWORD or prompt)
BANYAN_DEMO_PASSWORD=… uv run banyan seed-demo   # demo users demo/demo2, accounts, contents, ideas, numbers
BANYAN_TOKEN=… uv run banyan mcp         # MCP over stdio for agents (token via env, not argv)
uv run alembic revision --autogenerate --rev-id 0002 -m "…"   # next number; keeps 0001, 0002, … in order

# Optional PostgreSQL on 127.0.0.1:5434 (prints the URLs to export)
scripts/dev-db.sh start

# Frontend — hot reload, proxies /api/* and /mcp to 8010
cd web && pnpm install && pnpm dev       # http://127.0.0.1:3010
pnpm build                               # static export to web/out
pnpm gen:api                             # lib/api-types.ts from the running backend's OpenAPI

# Docker — one process, one port; keys are generated into the volume on first start
docker build -t banyan .                 # single-process image (--build-arg WITH_FFMPEG=1 adds ffprobe)
docker run -p 127.0.0.1:8010:8010 -v banyan-data:/data banyan   # UI at http://127.0.0.1:8010
scripts/docker-smoke.sh banyan           # what CI runs on the image: health, UI, deep link, 404s, keys kept

# Desktop (macOS / Windows / Linux)
scripts/build-desktop.sh                 # web export → PyInstaller sidecar → installers in desktop/release/
scripts/build-desktop.sh --sidecar-only  # just the sidecar, into desktop/resources/sidecar/
cd desktop && pnpm install && pnpm start # the shell (built sidecar, else `uv run` on backend/)
BANYAN_DESKTOP_PORT=18020 BANYAN_DESKTOP_DATA_DIR=/tmp/b pnpm start   # without touching 8010 or real data
```

Checks (in `backend/`): `uv run ruff check banyan tests && uv run ruff format --check banyan tests`,
`uv run mypy`, `uv run pytest` (runs on SQLite; set `BANYAN_TEST_DATABASE_URL` to a database whose
name ends in `_test` to also run every database test on PostgreSQL — CI does). Frontend (in `web/`):
`pnpm typecheck && pnpm check:i18n && pnpm build`. Desktop (in `desktop/`): `pnpm typecheck`.

## Rules

- **Design first.** A change to a module boundary, a state machine, a platform capability or
  an MCP tool is written into `docs/` in the same pull request as the code.
- **No platform passwords, ever.** Credentials are channel-held sessions or API tokens, and
  tokens are encrypted at rest (see `docs/11-安全合规与风控.md`).
- **Nothing publishes without a human decision.** Every publish path ends in an explicit submit
  made from a human session (the manual channel's equivalent: the human publishes and pastes
  the link back). Agents get no shortcut by default: agent-submit is a per-token opt-in
  (`allow_agent_submit`, off by default), only for `low`/`medium` risk platforms, never for
  `high`. The gate is enforced in `services/` by *who is acting* (human session vs token), never
  per entry point, so REST, MCP and the worker cannot disagree (`docs/08-MCP与Agent.md` §4).
- **Only what platforms make easy.** Automate a platform only where it is open and stable: the X API,
  existing community MCP servers (B站, 知乎…), and the browser extension that fills publish pages
  but never submits. No server-side browser automation, no dependency on MultiPost, no
  home-grown platform APIs; anything hard to keep working is left to the human with copy
  guidance (`docs/02-系统架构.md` §1, `docs/05-内容与同步发布.md` §5).
- **Portable SQL only.** Models use SQLAlchemy generic types; dialect-specific SQL lives in
  `banyan/db/sqlite.py`, `banyan/db/postgres.py` and `banyan/migrations/` and nowhere else. Never use
  arrays, `SKIP LOCKED`, `ON CONFLICT`, `RETURNING`, `ILIKE`, `jsonb` operators or `PRAGMA` outside
  those files; upserts go through `banyan/db/ops.py`, timestamps through `UTCDateTime`. CI runs the
  tests on both databases — keep it green on both (`docs/03-数据模型.md` §2).
- **Services stay synchronous.** `services/` is sync and never imports `channels/`; anything that
  awaits a channel lives in `flows/` and reaches services via `asyncio.to_thread`. Never hold a
  database transaction across a network call (`docs/02-系统架构.md` §3).
- **The frontend is statically exported.** No Next middleware, no route handlers, no SSR, no
  `next/image` optimisation. Auth redirects are client-side; the API is the final gate. The
  backend serves the export, so production is one process on one port. In-app links go through
  `history.pushState` (`AppLink`), never `<Link>` or `router.push()` (`docs/10-前端设计.md` §10).
- **Names are shared across layers.** Platform codes, content types, states and tool names
  listed in `docs/02-系统架构.md` and `docs/03-数据模型.md` are used verbatim in Python,
  TypeScript and SQL. Rename in the docs first.

## Conventions

Same as the sibling project kivi-ui, so the two feel like one codebase:

- Python 3.11+, `ruff` with line length 110, rules `E, F, I, B, UP` (ignore `B008` for FastAPI
  parameter defaults), `mypy` strict on `banyan/`. Exception: vendored third-party code under
  `banyan/platforms/vendor/` is kept as published, excluded from ruff and mypy, and listed in
  `THIRD_PARTY_NOTICES.md`.
- Pydantic v2 models define every request and response; routes stay thin, logic lives in
  `services/`; SQLAlchemy 2 ORM with typed `Mapped[]` columns; Alembic migrations with
  `render_as_batch`, branching on dialect only inside the migration.
- Channel adapters (`banyan/channels/`) implement the `Publisher` / `Collector` protocols. Add a
  platform by adding a capability entry to the registry (plus channel-specific mapping only where
  a channel needs it), not by editing the core.
- Frontend: Next.js App Router, BoardUI components copied under `web/components/` (keep the
  MIT notice), project components under `web/components/banyan/`, semantic colour tokens only,
  `cx()` for class merging, all UI strings through the i18n layer (zh-CN and en).
- Comments explain *why*. Match the density and tone of the surrounding code.

## Repository map

```
docs/        design documents (Chinese), numbered in reading order
backend/     FastAPI + SQLAlchemy + Pydantic   (package: banyan, distribution: banyan-platform)
web/         Next.js 16 + BoardUI, static export
desktop/     Electron shell (src/, TypeScript) + PyInstaller sidecar spec (sidecar/) + electron-builder.yml
extension/   (P2) Banyan browser extension: fills publish pages only, never submits
Dockerfile   multi-stage build, single-process runtime
scripts/     dev-db.sh (optional PostgreSQL), build-desktop.sh, screenshots
skills/      agent skills (banyan-ops)
```
