# banyan backend

FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic. Runs on **SQLite by default** or **PostgreSQL**
(set `BANYAN_DATABASE_URL`). Package name `banyan`, distribution name `banyan-platform`
(PyPI's `banyan` is taken).

> Status: P1–P4 implemented and verified across SQLite & PostgreSQL (`uv sync && uv run banyan serve`).
> The layout is in [`docs/02-系统架构.md`](../docs/02-系统架构.md#3-后端分层), the database rules in
> [`docs/03-数据模型.md`](../docs/03-数据模型.md#2-可移植性规则), and the roadmap in
> [`docs/12-路线图.md`](../docs/12-路线图.md).

CLI entry points (`banyan`): `serve` (UI + REST API + Streamable HTTP `/mcp` on one port, worker in-process),
`worker`, `mcp` (`stdio` MCP server; token via `BANYAN_TOKEN` env var),
`db upgrade|check|backup|restore|export|import`, `create-admin`, `seed-demo`, and `key rotate`.

In production the backend also serves the exported frontend — from the copy packaged in
`banyan/static/`, or from `BANYAN_WEB_DIR` when set — so one process handles the UI, `/api/v1`
and `/mcp`.
