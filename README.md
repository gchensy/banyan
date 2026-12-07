<div align="center">

# Banyan

**Self-hosted, agent-friendly social media manager: one draft, every platform.**

Accounts · Content · Cross-posting · Analytics · Materials · MCP

**English** · [简体中文](README.zh-CN.md)

</div>

> **Status: early development (roadmap P1).** The backend skeleton runs; most features are not
> built yet. The design lives in [`docs/`](docs/README.md) and is the thing to read first.

## Why "Banyan"

A banyan tree starts as a single trunk and grows into a forest of its own: one root system,
countless branches. That is the whole idea — **one draft, a forest of posts**, all fed from the
same root.

## What it is for

Posting the same idea to 小红书, X, Bilibili and Zhihu today means four editors, four length
limits, four tag syntaxes, four places to check how a post did, and a notes app holding it all
together. Banyan puts that in one self-hosted place, and lets an AI agent drive it through MCP
without ever giving the agent a free hand to publish.

| Module | In one line |
| --- | --- |
| Accounts | Connect accounts without storing a password; see login health and follower growth |
| Content | One master draft, one validated variant per platform, human review before anything ships |
| Cross-posting | Fill-then-confirm publishing through pluggable channels: manual, Banyan's own fill-only browser extension, community MCP servers, the X API |
| Analytics | Per-post metrics over time, per-account growth, and "which platform won for this topic" |
| Materials | Images, covers, hooks, tag sets and competitor bookmarks, with usage history |
| MCP & Agent | Banyan is both an MCP server (your agent runs the content loop) and an MCP client (community servers become channels) |
| Runs anywhere | One process, one port. Docker image, desktop apps for macOS / Windows / Linux, or plain CLI. SQLite by default, PostgreSQL when you need it |

## Principles

1. **No passwords.** Banyan never asks for a platform password; it rides on sessions held by a channel.
2. **Fill first, confirm, then submit.** Nothing is published without a human "go". Agent-submit is an explicit per-token opt-in (off by default) and never available for high-risk platforms.
3. **One source of truth.** A fact about a platform or an account lives in exactly one place.
4. **Everything is audited.** Especially what agents did.
5. **Agents are first-class users.** Every capability in the UI has an MCP tool behind it, except the few a human must do in person (approving a draft, confirming a high-risk post, creating tokens).

## Run it

One code base, three shapes. All of them serve the UI, the REST API and MCP on a single port:

```bash
# Docker: one process, one volume, SQLite by default.
# Keys are generated on first start and kept in the volume; see docs/13 §3.2 to supply your own.
docker run -d -p 127.0.0.1:8010:8010 -v banyan-data:/data ghcr.io/gchensy/banyan:latest
# Until images are published, build it from this repository and run `banyan` instead:
docker build -t banyan .
```

| Shape | Database | Best for |
| --- | --- | --- |
| Docker | SQLite (default) or PostgreSQL | servers, NAS, always-on |
| Desktop app · macOS / Windows / Linux (Electron) | SQLite | individuals; can launch local stdio MCP servers |
| CLI · `uv tool install banyan-platform` | SQLite | developers |

## Stack

FastAPI · Pydantic v2 · SQLAlchemy 2 · SQLite (default) or PostgreSQL · Next.js 16 · React 19 · Tailwind CSS 4 · BoardUI · Electron

## Documentation

Start at [`docs/README.md`](docs/README.md).
For MCP client setup (Claude Code, Codex, Hermes, OpenClaw, Docker) and the bundled `banyan-ops` agent skill, see [`skills/banyan-ops/README.md`](skills/banyan-ops/README.md).

## License

[MIT](LICENSE). Platform names and trademarks belong to their respective owners; Banyan is not
affiliated with any of them.
