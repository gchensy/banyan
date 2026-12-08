<div align="center">

<img src="web/app/icon.svg" width="76" height="76" alt="Banyan logo" />

# Banyan

**Self-hosted, agent-friendly social media manager: one draft, every platform.**

*Accounts · Multi-Platform Editor · Fill-Then-Confirm Publishing · Analytics · Materials · Bidirectional MCP*

<p>
  <a href="https://github.com/gchensy/banyan/releases/latest"><img src="https://img.shields.io/github/v/release/gchensy/banyan?display_name=tag" alt="Latest Release" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/ci.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/desktop.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/desktop.yml/badge.svg" alt="Desktop" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/extension.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/extension.yml/badge.svg" alt="Extension" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/docker.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/docker.yml/badge.svg" alt="Docker" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/python-3.11+-3776AB.svg" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-42%20tools%20%C2%B7%205%20resources-6366f1.svg" alt="MCP 42 tools" />
  <img src="https://img.shields.io/badge/DB-SQLite%20%7C%20PostgreSQL-0ea5e9.svg" alt="SQLite and PostgreSQL" />
</p>

<p>
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p>
  <a href="#feature-tour">Feature Tour</a> ·
  <a href="#platforms--channels">Platforms & Channels</a> ·
  <a href="#ai-agents--mcp">AI Agents & MCP</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#roadmap">Roadmap</a> ·
  <a href="#documentation">Docs</a>
</p>

<br />

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/en/overview-dark.webp" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/screenshots/en/overview-light.webp" />
  <img src="docs/assets/screenshots/en/overview-light.webp" alt="Banyan Overview Dashboard (adapts to light and dark mode)" width="100%" />
</picture>

<sub>Banyan Overview Dashboard — native Light & Dark themes, bilingual UI (English & 简体中文), served from a single lightweight process.</sub>

</div>

---

## Why "Banyan"

A banyan tree starts as a single trunk and grows into a forest of its own: one root system, countless branches. That is the whole idea — **one draft, a forest of posts**, all fed from the same root.

Publishing the same idea to **Xiaohongshu (RED)**, **X**, **Bilibili**, and **Zhihu** today means four editors, four length counters, four tag syntaxes, four image aspect ratios, four analytics dashboards, and a scattered notes app gluing it all together. **Banyan** brings the entire content loop into one self-hosted workspace — and lets AI agents assist via **MCP** without ever giving an agent a free hand to publish behind your back.

### Five Core Principles

| Principle | What it means in practice |
| --- | --- |
| **No platform passwords, ever** | Banyan never asks for or stores platform passwords. It rides on your browser's own session, official API tokens (encrypted at rest), or community MCP servers. |
| **Fill first, confirm, then submit** | Nothing ships without a human decision. Agent-submit is a per-token opt-in (**off by default**), limited to `low`/`medium` risk platforms, and **unconditionally refused** on high-risk platforms. |
| **Single source of truth** | Platform rules live in one capability registry; content facts live in one master draft; metrics live in one snapshot timeline. |
| **Everything is audited** | Every human action and every MCP tool call is recorded (`agent_runs` sanitized trace for 90 days + permanent `audit_logs`). |
| **Agents are first-class users** | Nearly every UI capability has a matching MCP tool (`42` tools, `5` `banyan://` resources, `2` prompts) — except actions a human must perform in person (approving agent edits, high-risk publishing, managing API tokens). |

---

## Feature Tour

### 1. One Draft, Every Platform — 3-Column Content & Variant Editor

Write platform-neutral ideas once in the **Master draft** column, adapt per-platform variants in the center (including **X threads** with official weighted character counting), and catch rule violations **before** you publish: title & body limits, `#tag#` vs `#tag` syntax, image count & aspect ratios, sensitive/commercial word lists, and a live card preview. When an AI agent edits a variant via MCP, Banyan flags it and blocks publishing until a human reviews and clicks **Approve**.

<img src="docs/assets/screenshots/en/editor.webp" alt="Banyan 3-column content and platform variant editor showing live validation and agent edit review banner" width="100%" />

---

### 2. Fill-Then-Confirm Cross-Posting & Pluggable Channels

Every publish job freezes the validated payload for each target and tracks live cross-platform progress. High-risk platforms stay on **Manual copy guidance** (one-click copy title, platform-formatted tags, media download, and link backfill) or **Banyan's fill-only Chromium MV3 browser extension**, while open platforms can connect to the **X Official API v2** or **community MCP servers**. If a submission times out, targets move to `unknown` for reconciliation rather than silently double-posting.

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/publish.webp" alt="Publish center showing cross-platform progress and Xiaohongshu copy guidance package" width="100%" />
      <p align="center"><sub><b>Publish Center</b> — live target progress, high-risk badge, one-click copy package & permalink backfill</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/channels.webp" alt="Pluggable publish channels: browser extension, X Official API v2, and built-in manual channel" width="100%" />
      <p align="center"><sub><b>Pluggable Channels</b> — Chromium MV3 extension pairing, X Official API v2, Community MCP & built-in Manual</sub></p>
    </td>
  </tr>
</table>

---

### 3. Publish Calendar, Ideas Kanban & Material Library

Plan your publishing cadence visually, move topics from raw sparks to finished drafts, and keep platform-ready visuals and reusable copy snippets in one searchable library.

<img src="docs/assets/screenshots/en/calendar.webp" alt="Publish calendar showing published posts, scheduled posts, and dated ideas" width="100%" />

<p align="center"><sub><b>Publish Calendar</b> — Month, Week & Agenda views combining published posts, scheduled targets, and dated ideas with drag-to-reschedule</sub></p>

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/ideas.webp" alt="5-column Ideas Kanban board with priority scores and draft/published linking" width="100%" />
      <p align="center"><sub><b>Ideas Kanban & Bookmarks</b> — 5-stage pipeline (<code>Inbox → Done</code>), priority scoring, rule-based topic suggestions & content linking</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/materials.webp" alt="Material library with aspect-ratio filters, covers, hooks, tagsets, and templates" width="100%" />
      <p align="center"><sub><b>Material Library</b> — images, covers, videos, hooks, tag sets & templates with built-in platform aspect-ratio presets (<code>3:4</code>, <code>9:16</code>, <code>16:9</code>, <code>1:1</code>)</sub></p>
    </td>
  </tr>
</table>

---

### 4. 5-Dimension History Analytics & Automated Weekly Reports

Stop guessing which platform or format actually works. Banyan tracks multi-window snapshots (`D+1`, `D+7`, `D+30`, `Latest`) and daily account follower growth without ever fabricating zeros for missing data — comparing posts across platforms by **median engagement rate (ER)**, spotting `3× / 0.3×` anomalies, supporting 3-step CSV import with rollback, and compiling a ready-to-share **Weekly Report** every Monday with one-click Markdown export.

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/analytics.webp" alt="5-dimension history analytics showing cross-platform engagement rate comparison matrix" width="100%" />
      <p align="center"><sub><b>History Analytics</b> — cross-platform ER winner matrix, platform boxplots, topic/series trends, format analysis & CSV export</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/report.webp" alt="Automated weekly analytics report with platform metrics and Markdown export" width="100%" />
      <p align="center"><sub><b>Weekly Reports</b> — automated Mon–Sun wrap-ups with per-platform median ER, net follower gain & Markdown download</sub></p>
    </td>
  </tr>
</table>

---

### 5. Built for AI Agents — Bidirectional MCP & Hard Guardrails

Connect **Claude Code**, **Codex**, **Hermes**, **OpenClaw**, or **Antigravity** via local `stdio` (`banyan mcp`) or same-port Streamable HTTP (`/mcp`) alongside the bundled [`banyan-ops`](skills/banyan-ops/README.md) agent skill. Your agent can inspect analytics, suggest topics, draft and validate variants across platforms — while Banyan enforces scoped tokens, sliding-window & daily rate limits, full argument-redacted tracing in **Agent Runs**, and an unbypassable human gate on high-risk platforms (`HIGH_RISK_REQUIRES_UI`).

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/agent-runs.webp" alt="Agent runs audit log showing MCP tool calls and HIGH_RISK_REQUIRES_UI safety block" width="100%" />
      <p align="center"><sub><b>Agent Runs Audit</b> — sanitized 90-day trace of every MCP call, including live <code>HIGH_RISK_REQUIRES_UI</code> enforcement</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/en/tokens.webp" alt="API tokens and MCP setup guide showing scopes, allow agent submit toggle, and stdio/HTTP endpoints" width="100%" />
      <p align="center"><sub><b>API Tokens & MCP Guide</b> — scoped tokens, human-only <code>Allow agent submit</code> toggle, rate limits & copy-ready MCP config</sub></p>
    </td>
  </tr>
</table>

---

## Platforms & Channels

Platform rules are maintained as data in [`backend/banyan/platforms/registry.py`](backend/banyan/platforms/registry.py). Banyan follows a pragmatic rule: **automate only where platforms are open and stable; keep high-risk platforms strictly human-confirmed.**

| Platform | Code | Content Types | Risk Level | Publishing & Prefill Channels | Highlights |
| --- | --- | --- | --- | --- | --- |
| **Xiaohongshu (RED)** | `xiaohongshu` | Post (`dynamic`), Video | `high` | Manual copy guidance · Extension (opens publish page) · Community MCP (health/collect only) | 20-char title check, 1000-char body, `#tag#` syntax, `3:4` / `9:16` crop presets; **human UI submit only** |
| **X (Twitter)** | `x` | Post / Thread (`dynamic`), Video | `low` | **X Official API v2** · Extension (prefills `body` & `media`) · Manual | Official X weighted character counter, multi-tweet threads, `16:9` / `1:1` crop presets |
| **Bilibili** | `bilibili` | Video, Article, Dynamic | `medium` | **Extension** (prefills video `media`/`title`/`body`/`tags`, article Markdown→HTML, dynamic `body`) · Community MCP · Manual | Supports dynamic, column articles (Markdown), and video uploads (`16:9` cover preset) |
| **Zhihu** | `zhihu` | Article, Dynamic (想法) | `medium` | Community MCP · Extension (opens publish page) · Manual | Markdown long-form articles & short posts, topic tag formatting |

> **About the Chromium MV3 Browser Extension ([`extension/`](extension/README.md)):**
> Runs inside your own Chrome or Edge browser, prefills publish editors via pure DOM fillers, streams large video files in 3 MiB chunks over `chrome.runtime.Port`, **never clicks Publish**, and **never reads cookies** (`chrome.cookies` and `document.cookie` are banned by ESLint and invariant tests). Works identically with Docker, CLI, and Desktop deployments.

---

## Architecture

One codebase, one process, one port (`8010`). The Next.js frontend is statically exported and served by FastAPI alongside `/api/v1` and `/mcp`, with an in-process async job worker and zero external broker dependencies (no Redis or Celery required).

```mermaid
flowchart LR
    subgraph Clients["Clients & Integrations"]
        UI["Web UI / Electron Desktop<br/>(Next.js 16 · BoardUI · Light/Dark · EN/ZH)"]
        EXT["Chromium MV3 Extension<br/>(Fill-only, never submits)"]
        AGENT["AI Agents<br/>(Claude Code · Codex · Hermes · OpenClaw)"]
    end

    subgraph Core["Banyan Single Process (:8010)"]
        API["FastAPI Server<br/>Static UI · /api/v1 · /mcp"]
        SVC["Sync Domain Services<br/>Validation · Human Gates · Analytics"]
        FLOW["Async Flows & In-Process Worker<br/>Scheduling · Prefill · Reports · Webhooks"]
        API --> SVC
        API --> FLOW
        FLOW --> SVC
    end

    subgraph Storage["Storage"]
        DB[("SQLite (default, FTS5)<br/>or PostgreSQL 16+ (tsvector)")]
        MEDIA["Local Media & Secrets"]
    end

    subgraph Channels["Pluggable Channels"]
        MANUAL["Manual Copy Package"]
        XAPI["X Official API v2"]
        CMCP["Community MCP Servers"]
    end

    UI <--> API
    EXT <-->|"Pairing + Polling"| API
    AGENT <-->|"stdio or Streamable HTTP"| API
    SVC --> DB
    SVC --> MEDIA
    FLOW --> MANUAL
    FLOW --> XAPI
    FLOW --> CMCP
```

---

## Quick Start

Choose any of the three deployment shapes — they share the exact same backend, web UI, REST API, and MCP server:

| Shape | Database | Idle Footprint | Best For |
| --- | --- | --- | --- |
| **Docker** | SQLite (default) or PostgreSQL 16+ | ~100–150 MB RAM, ≈0% CPU | Servers, NAS, home labs, always-on setups |
| **Desktop App** (macOS / Windows / Linux · Electron) | SQLite | Tray mode ~160–320 MB | Solo creators; can launch local `stdio` MCP servers |
| **CLI / Source** (`uv`) | SQLite or PostgreSQL | ~100 MB RAM | Developers and contributors |

### Option 1: Docker (Fastest)

```bash
# Run one container with a named volume (multi-arch linux/amd64 + linux/arm64)
# Keys are generated on first start and persisted in /data
docker run -d --name banyan \
  -p 127.0.0.1:8010:8010 \
  -v banyan-data:/data \
  ghcr.io/gchensy/banyan:latest
```

*(Prefer building locally? Run `docker build -t banyan .` and replace the image name with `banyan`.)*

Open **`http://127.0.0.1:8010`**, grab the one-time setup code from `docker logs banyan`, and create your administrator account.

<details>
<summary><b>Want to explore with realistic demo data right away?</b></summary>

```bash
# Seed demo accounts, 35-day follower snapshots, multi-platform contents, ideas, materials & bookmarks
docker run --rm -v banyan-data:/data -e BANYAN_DEMO_PASSWORD="ChangeMeDemo123!" ghcr.io/gchensy/banyan:latest seed-demo
```

Then start the container and sign in as **`demo`** (admin) or **`demo2`** (member).

</details>

<details>
<summary><b>Running with PostgreSQL (Docker Compose example)</b></summary>

```yaml
services:
  app:
    image: ghcr.io/gchensy/banyan:latest
    ports:
      - "127.0.0.1:8010:8010"
    volumes:
      - banyan-data:/data
    environment:
      BANYAN_TIMEZONE: Asia/Shanghai
      BANYAN_DATABASE_URL: postgresql+psycopg://banyan:banyan@postgres:5432/banyan
    restart: unless-stopped
    depends_on:
      postgres:
        condition: service_healthy

  postgres:
    image: postgres:18
    environment:
      POSTGRES_USER: banyan
      POSTGRES_PASSWORD: banyan
      POSTGRES_DB: banyan
    volumes:
      - banyan-pg:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U banyan -d banyan"]
      interval: 5s
      timeout: 5s
      retries: 10

volumes:
  banyan-data:
  banyan-pg:
```

You can also migrate cleanly between SQLite and PostgreSQL at any time via `banyan db export` / `banyan db import`, and rotate encryption keys with `banyan key rotate`. See [`docs/13-部署与客户端.md`](docs/13-部署与客户端.md) for HTTPS reverse proxy and production hardening instructions.

</details>

### Option 2: Run From Source (Local Preview / Development)

Requires **Python 3.11+**, [**uv**](https://docs.astral.sh/uv/), and **Node.js 22+ / pnpm**.

```bash
# 1. Build the static frontend export
cd web && pnpm install && pnpm build

# 2. Install backend dependencies & seed demo data into a local folder
cd ../backend && uv sync
BANYAN_DATA_DIR=.preview-data BANYAN_DEMO_PASSWORD="ChangeMeDemo123!" uv run banyan seed-demo

# 3. Serve the UI, REST API, and /mcp on one port
BANYAN_WEB_DIR=../web/out BANYAN_DATA_DIR=.preview-data uv run banyan serve
```

Visit **`http://127.0.0.1:8010`** and sign in with `demo` / `ChangeMeDemo123!`.
For frontend hot-reload development, run `cd web && pnpm dev` on `http://127.0.0.1:3010` (proxies `/api/*` and `/mcp` to `:8010`).

### Option 3: Desktop App & Browser Extension

- **Desktop App (macOS / Windows / Linux):** Download the prebuilt installer (`.dmg` / `.exe` / `.AppImage` / `.deb`) from [GitHub Releases](https://github.com/gchensy/banyan/releases), or build locally with `scripts/build-desktop.sh` (`cd desktop && pnpm install && pnpm start` for dev). See [`desktop/README.md`](desktop/README.md) for unsigned-build launch tips.
- **Browser Extension (Chrome / Edge MV3):** Download `Banyan-*-extension.zip` from [GitHub Releases](https://github.com/gchensy/banyan/releases) and extract it (or build from source with `cd extension && pnpm install && pnpm build`), load the unpacked folder in `chrome://extensions`, and pair from **Settings → Channels**. See [`extension/README.md`](extension/README.md).

---

## AI Agents & MCP

Banyan ships a native **MCP server** (supporting both `stdio` and Streamable HTTP `/mcp`, protocol `2025-03-26` / `2024-11-05`) and a ready-to-install operations skill at [`skills/banyan-ops/`](skills/banyan-ops/README.md):

- **42 MCP tools** covering accounts, contents, platform variants, validation, publish preparation & lifecycle, 5-dimension analytics, topic ideation, weekly reports, materials, bookmarks, and channels.
- **5 `banyan://` resources** (`banyan://platforms/capabilities`, `banyan://ideas/inbox`, `banyan://reports/latest`, `banyan://accounts/{id}/profile`, `banyan://contents/{id}`).
- **2 workflow prompts** (`draft-variants` and `weekly-review`).
- **Built-in guardrails**: `BANYAN_TOKEN` via environment variable only (never CLI argv), default rate limits (`60 req/min`, `20 write/min`, `50 confirm_publish/day`), mandatory human review of agent-modified drafts (`AGENT_EDITS_UNREVIEWED`), and unconditional block on high-risk platform submission (`HIGH_RISK_REQUIRES_UI`).

**Example — Connect Claude Code via Streamable HTTP (`.mcp.json`):**

```json
{
  "mcpServers": {
    "banyan": {
      "type": "http",
      "url": "http://127.0.0.1:8010/mcp",
      "headers": {
        "Authorization": "Bearer ${BANYAN_TOKEN}"
      }
    }
  }
}
```

For **Claude Code**, **Codex**, **Hermes**, **OpenClaw**, **Antigravity**, and **Docker `stdio`** setup guides + skill installation, read [`skills/banyan-ops/README.md`](skills/banyan-ops/README.md).

---

## Roadmap

| Phase | Scope | Status |
| --- | --- | --- |
| **P0** | Architecture, data model, platform registry, MCP & security design docs (`docs/01`–`13`) | ✅ Completed |
| **P1** | Core backend & SQLite/PostgreSQL dual-DB CI, 3-column editor & validation, manual publish loop, ideas Kanban, bookmarks, materials, single-process Docker, bilingual Light/Dark UI | ✅ Completed & Accepted |
| **P2** | Electron desktop app (4-OS CI matrix), Chromium MV3 fill-only browser extension, channel wizard, publish calendar & scheduling, material aspect-ratio cropping, outbound webhooks, audit filters | ✅ Implemented & CI Green *(real-device/store checks pending)* |
| **P3** | PostgreSQL production support & dual-DB FTS (`FTS5` / `tsvector`), `db export/import` & `key rotate`, X Official API v2 & community MCP client channels, `unknown` reconciliation, 3-step CSV import, 5-dimension history analytics, rule-based topic suggestions, automated weekly reports | ✅ Implemented & Dual-DB Accepted *(live platform smoke tests pending)* |
| **P4** | Native MCP server (`stdio` + Streamable HTTP `/mcp`, 42 tools / 5 resources / 2 prompts), `agent_runs` audit UI, per-token rate limiter, bundled `skills/banyan-ops` skill | ✅ Implemented & Dual-DB Accepted *(external client smoke runs pending)* |
| **P5** | Additional platforms (Weibo, Douyin, TikTok, Bluesky, Mastodon), team approval workflows, Obsidian/Markdown import, browser clipper, community skill packs | 🔜 On-demand |

Detailed progress and acceptance baselines live in [`docs/12-路线图.md`](docs/12-路线图.md) and [`docs/交接.md`](docs/交接.md).

---

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Backend** | Python 3.11+ · FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · Argon2 · Cryptography |
| **Database** | SQLite (default, WAL + FTS5) · PostgreSQL 16+ (connection pooling + `tsvector`) |
| **Frontend** | Next.js 16 (static export) · React 19 · TypeScript · Tailwind CSS 4 · TanStack Query & Table · [BoardUI](web/components/BOARDUI-LICENSE) |
| **Desktop & Extension** | Electron + PyInstaller sidecar (macOS / Windows / Linux) · Chromium Manifest V3 (TypeScript · esbuild · Vitest) |
| **AI & Automation** | Native JSON-RPC 2.0 MCP Server & Client (`stdio` + Streamable HTTP) · Bundled `banyan-ops` Agent Skill |

---

## Documentation

| Document | Description |
| --- | --- |
| [`docs/README.md`](docs/README.md) | Complete design documentation index (`01`–`13`, source of truth for architecture, schemas, API, security & deployment) |
| [`skills/banyan-ops/README.md`](skills/banyan-ops/README.md) | Bilingual MCP client setup (Claude Code, Codex, Hermes, OpenClaw, Antigravity, Docker) & `banyan-ops` skill installation |
| [`extension/README.md`](extension/README.md) | Chromium MV3 fill-only browser extension build, pairing & supported DOM fillers |
| [`desktop/README.md`](desktop/README.md) | Electron + PyInstaller desktop shell development, packaging & signing guide |
| [`backend/README.md`](backend/README.md) · [`web/README.md`](web/README.md) | Backend & statically exported frontend architecture and development commands |

---

## Contributing & License

Contributions, bug reports, platform capability updates, and new channel/skill ideas are welcome!
Before submitting a pull request, please read [`CLAUDE.md`](CLAUDE.md) and [`docs/README.md`](docs/README.md) for architecture boundaries, portable SQL rules, and verification commands (`ruff`, `mypy`, `pytest` on SQLite & PostgreSQL, `pnpm typecheck && pnpm check:i18n && pnpm build`).

Released under the [MIT License](LICENSE). Third-party notices are listed in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Platform names and trademarks belong to their respective owners; Banyan is not affiliated with any of them.
