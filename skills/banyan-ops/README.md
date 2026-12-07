# `banyan-ops` Agent Skill · Installation & MCP Setup

> **English & 简体中文指南** — Connect **Claude Code**, **Codex**, **Hermes**, **OpenClaw**, **Antigravity**, or **Docker** agents to your self-hosted **Banyan** instance via MCP, and install the [`SKILL.md`](SKILL.md) operations playbook.

---

## 1. Prerequisites & Security Rules / 前置准备与安全须知

### Create a scoped API token / 创建 API 令牌

1. Open Banyan in your browser or desktop app and go to **Settings → API Tokens** (**设置 → API 令牌**).
2. Create a token (plaintext is shown **once**; Banyan stores only its hash).
   - **Recommended minimum scopes**: `read` + `write` (covers ideation, master drafts, platform variants, validation, analytics, manual backfills, and `prepare_publish`).
   - Add `publish` only if you intentionally want to enable `allow_agent_submit` for `low`/`medium` risk platforms (such as X, Zhihu, or Bilibili). `allow_agent_submit` is **OFF by default** and can only be toggled by a human UI session. High-risk platforms (such as Xiaohongshu / 小红书) **always** require human confirmation in the UI (`HIGH_RISK_REQUIRES_UI`).
3. Export the token into your environment — replace `<your-token>` with the token you just created:

```bash
export BANYAN_TOKEN="<your-token>"
```

### Mandatory security rules / 必须遵守的安全边界

- **`BANYAN_TOKEN` via environment variable ONLY — NEVER in CLI argv!**
  Do **not** pass your token on a command line (for example, never run `--token <your-token>`, `-e BANYAN_TOKEN=<your-token>`, or shell-expanded `--header "Authorization: Bearer $BANYAN_TOKEN"`). Command-line arguments appear in process listings (`ps`) and shell history. `banyan mcp` reads `BANYAN_TOKEN` exclusively from the environment.
  **严禁把令牌放进命令行参数**（会暴露在进程列表和 shell 历史中）；始终通过环境变量 `BANYAN_TOKEN` 传入。
- **NEVER expose raw Streamable HTTP (`http://127.0.0.1:8010/mcp`) to the public internet!**
  Keep Banyan bound to loopback (`127.0.0.1:8010`). For remote agents, always use an **SSH tunnel** or an **HTTPS reverse proxy** with TLS.
  **切勿将未加密的 HTTP `/mcp` 端口直接暴露到公网**；远程访问必须走 SSH 隧道或带 HTTPS 的反向代理。
- **OS-user isolation (optional hardening) / 同机隔离提示**:
  Desktop mode protects its loopback port with a per-launch secret, so agents must present a scoped Bearer token. If you want strong isolation from shell-capable agents on the same host, run the agent in a separate OS user, sandbox, or container with only `BANYAN_TOKEN`.

---

## 2. Install the Skill / 安装 Skill

You can either hand this directory to your agent and ask it to install `skills/banyan-ops/SKILL.md` into its own skill directory, or copy/symlink it directly:

你可以直接把本指引交给 agent 让它自己放进 skill 目录，或按下方路径复制 / 软链整个 `skills/banyan-ops/` 目录：

| Agent | Skill Directory / Skill 目录 | Command Example / 示例命令 |
| --- | --- | --- |
| **Claude Code** | `~/.claude/skills/banyan-ops/` (user) or `.claude/skills/banyan-ops/` (project) | `mkdir -p ~/.claude/skills && cp -r skills/banyan-ops ~/.claude/skills/banyan-ops` |
| **Codex** | `~/.codex/skills/banyan-ops/` or `.agents/skills/banyan-ops/` | `mkdir -p ~/.codex/skills && cp -r skills/banyan-ops ~/.codex/skills/banyan-ops` |
| **Hermes** | `~/.hermes/skills/banyan-ops/` | `mkdir -p ~/.hermes/skills && cp -r skills/banyan-ops ~/.hermes/skills/banyan-ops` |
| **OpenClaw** | `~/.openclaw/skills/banyan-ops/` (or `<workspace>/skills/banyan-ops/`) | `mkdir -p ~/.openclaw/skills && cp -r skills/banyan-ops ~/.openclaw/skills/banyan-ops` |
| **Antigravity** | `~/.gemini/antigravity/skills/banyan-ops/` or `.agents/skills/banyan-ops/` | `mkdir -p ~/.gemini/antigravity/skills && cp -r skills/banyan-ops ~/.gemini/antigravity/skills/banyan-ops` |

---

## 3. Choose an MCP Transport / 选择 MCP 传输方式

| Transport / 传输 | Command or Endpoint / 命令或地址 | Best For / 适用场景 |
| --- | --- | --- |
| **Local stdio** | `banyan mcp` (or `uv --directory /path/to/banyan/backend run banyan mcp`) | Local CLI / source installs (`BANYAN_TOKEN` read from env; set `BANYAN_DATA_DIR` or `BANYAN_DATABASE_URL` if non-default) |
| **Docker stdio** | `docker exec -i -e BANYAN_TOKEN banyan banyan mcp` | Host agent connecting to a running local Banyan Docker container (`-e BANYAN_TOKEN` forwards the host env var without exposing its value in argv) |
| **Streamable HTTP** | `http://127.0.0.1:8010/mcp` (`Authorization: Bearer ${BANYAN_TOKEN}`) | Banyan Desktop app (prefers `127.0.0.1:8010`, falls back to a free loopback port if occupied — check Settings for the active URL), Docker/sidecar agents, or remote agents via **SSH tunnel / HTTPS reverse proxy** |

---

## 4. Client MCP Configurations / 各客户端配置示例

Ensure `BANYAN_TOKEN` is exported in your environment (never commit real tokens into git or config files; use `<your-token>` placeholders only in templates).

### Claude Code

Add a `.mcp.json` in your workspace (or register in `~/.claude.json`). Claude Code expands `${BANYAN_TOKEN}` from your environment at runtime without putting it into CLI argv.

**Option A — Local stdio (`banyan mcp`):**

```json
{
  "mcpServers": {
    "banyan": {
      "command": "banyan",
      "args": ["mcp"],
      "env": {
        "BANYAN_TOKEN": "${BANYAN_TOKEN}"
      }
    }
  }
}
```

> Running from a source checkout instead of `uv tool install banyan-platform`? Set `"command": "uv"` and `"args": ["--directory", "/path/to/banyan/backend", "run", "banyan", "mcp"]`, plus `"BANYAN_DATA_DIR"` if your database is not in `./data`.

**Option B — Streamable HTTP (Desktop app or running `banyan serve`):**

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

> If you prefer the CLI, use single-quoted `add-json` so your shell does **not** expand `${BANYAN_TOKEN}` into argv:
> `claude mcp add-json banyan '{"type":"http","url":"http://127.0.0.1:8010/mcp","headers":{"Authorization":"Bearer ${BANYAN_TOKEN}"}}'`

---

### Codex

Edit `~/.codex/config.toml` (Codex supports passing secret env var names directly so the token never lives in config files or argv):

**Option A — Local stdio:**

```toml
[mcp_servers.banyan]
command = "banyan"
args = ["mcp"]
env_vars = ["BANYAN_TOKEN"]
```

**Option B — Streamable HTTP:**

```toml
[mcp_servers.banyan]
url = "http://127.0.0.1:8010/mcp"
bearer_token_env_var = "BANYAN_TOKEN"
```

---

### Hermes

Edit `~/.hermes/config.yaml`:

**Option A — Local stdio:**

```yaml
mcp_servers:
  banyan:
    command: banyan
    args: ["mcp"]
    env:
      BANYAN_TOKEN: "${BANYAN_TOKEN}"
```

**Option B — Streamable HTTP:**

```yaml
mcp_servers:
  banyan:
    url: "http://127.0.0.1:8010/mcp"
    headers:
      Authorization: "Bearer ${BANYAN_TOKEN}"
```

---

### OpenClaw

Add Banyan to your OpenClaw MCP configuration (e.g. `~/.openclaw/openclaw.json` or workspace MCP config):

**Option A — Local stdio:**

```json
{
  "mcpServers": {
    "banyan": {
      "command": "banyan",
      "args": ["mcp"],
      "env": {
        "BANYAN_TOKEN": "${BANYAN_TOKEN}"
      }
    }
  }
}
```

**Option B — Streamable HTTP:**

```json
{
  "mcpServers": {
    "banyan": {
      "url": "http://127.0.0.1:8010/mcp",
      "headers": {
        "Authorization": "Bearer ${BANYAN_TOKEN}"
      }
    }
  }
}
```

---

### Docker

Assuming your Banyan container is named `banyan` (`docker run -d --name banyan -p 127.0.0.1:8010:8010 -v banyan-data:/data banyan`):

**Option A — Host agent via Docker stdio (zero secret in argv):**

Pass `-e BANYAN_TOKEN` **without** `=<value>` so `docker exec` inherits `BANYAN_TOKEN` from the caller's environment rather than putting the token in the process command line:

```bash
# Verify from a shell where BANYAN_TOKEN is already exported (never put the token in argv):
docker exec -i -e BANYAN_TOKEN banyan banyan mcp
```

JSON client configuration (Claude Code / OpenClaw / Antigravity):

```json
{
  "mcpServers": {
    "banyan": {
      "command": "docker",
      "args": ["exec", "-i", "-e", "BANYAN_TOKEN", "banyan", "banyan", "mcp"],
      "env": {
        "BANYAN_TOKEN": "${BANYAN_TOKEN}"
      }
    }
  }
}
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.banyan]
command = "docker"
args = ["exec", "-i", "-e", "BANYAN_TOKEN", "banyan", "banyan", "mcp"]
env_vars = ["BANYAN_TOKEN"]
```

**Option B — Streamable HTTP across Docker / remote hosts (SSH tunnel or HTTPS only):**

- **SSH tunnel (recommended for personal servers / 推荐用于个人服务器)**:
  ```bash
  ssh -N -L 8010:127.0.0.1:8010 <user>@<your-server>
  ```
  Then point your local agent at `http://127.0.0.1:8010/mcp`.
- **HTTPS reverse proxy (Caddy / Nginx / Traefik)**:
  Keep Banyan listening only on `127.0.0.1:8010`, terminate TLS in your reverse proxy at `https://<your-domain>/mcp`, add `<your-domain>` to `BANYAN_ALLOWED_HOSTS` (keep `127.0.0.1` for container health checks), set `BANYAN_COOKIE_SECURE=true`, and configure `BANYAN_TRUSTED_PROXIES`.
- **Never** publish `-p 0.0.0.0:8010:8010` directly to the public internet without TLS.

---

## 5. Quick Verification / 快速验证

After installing the skill and connecting MCP, try two prompts:

1. **Read-only health check / 只读连通性检查**:
   > "Read `banyan://platforms/capabilities`, list my Banyan accounts, and check the latest channel health status."
   > （“读取 `banyan://platforms/capabilities`，列出我的 Banyan 账号并查看最近一次通道健康状态。”）

2. **End-to-end human-in-the-loop drafting / 一稿多发草稿闭环**:
   > "Use Banyan to turn an idea from `banyan://ideas/inbox` into validated drafts for 小红书, X, B站, and 知乎, and stop so I can review and approve them in the UI."
   > （“用 Banyan 把 `banyan://ideas/inbox` 里的一条选题做成小红书、X、B站、知乎四个平台的已校验变体，写完停下来给我审。”）

---

## 6. Safety Defaults & Limits Quick Reference / 安全默认策略与限流

- **Human-in-the-loop by default / 默认人在环上**: Agents stop at `prepare_publish` (`ready` / `awaiting_manual`). Agent-modified variants always require human approval in the UI (`AGENT_EDITS_UNREVIEWED`), and high-risk platforms (`xiaohongshu`) always reject token submission (`HIGH_RISK_REQUIRES_UI`).
- **Per-token rate limits / 频控**: `60 req/min` total · `20 write/min` · `50 confirm_publish/day` (configurable default). Exceeding limits returns `RATE_LIMITED`.
- **Audit trail / 全程可追溯**: Every MCP call is stored in `agent_runs` (90 days, sanitized); every state change is permanently stored in `audit_logs` (`actor_type = agent`).
- Full design specification: [`docs/08-MCP与Agent.md`](../../docs/08-MCP与Agent.md).
