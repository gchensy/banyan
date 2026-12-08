<div align="center">

<img src="web/app/icon.svg" width="76" height="76" alt="Banyan logo" />

# Banyan

**开源自托管、对 AI Agent 友好的多平台自媒体管理系统：一稿成林。**

*账号管理 · 一稿多发编辑器 · 先填后发 · 五维度数据分析 · 素材库 · 双向 MCP*

<p>
  <a href="https://github.com/gchensy/banyan/releases/latest"><img src="https://img.shields.io/github/v/release/gchensy/banyan?display_name=tag" alt="Latest Release" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/ci.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/desktop.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/desktop.yml/badge.svg" alt="Desktop" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/extension.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/extension.yml/badge.svg" alt="Extension" /></a>
  <a href="https://github.com/gchensy/banyan/actions/workflows/docker.yml"><img src="https://github.com/gchensy/banyan/actions/workflows/docker.yml/badge.svg" alt="Docker" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/python-3.11+-3776AB.svg" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-42%20工具%20%C2%B7%205%20资源-6366f1.svg" alt="MCP 42 工具" />
  <img src="https://img.shields.io/badge/数据库-SQLite%20%7C%20PostgreSQL-0ea5e9.svg" alt="SQLite 与 PostgreSQL" />
</p>

<p>
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p>
  <a href="#功能展示">功能展示</a> ·
  <a href="#支持平台与通道能力">平台与通道</a> ·
  <a href="#ai-agent-与双向-mcp">AI Agent 与 MCP</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#路线图与现状">路线图</a> ·
  <a href="#文档导航">文档导航</a>
</p>

<br />

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screenshots/zh-CN/overview-dark.webp" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/screenshots/zh-CN/overview-light.webp" />
  <img src="docs/assets/screenshots/zh-CN/overview-light.webp" alt="Banyan 总览仪表盘（自动适配浅色与深色模式）" width="100%" />
</picture>

<sub>Banyan 总览界面 — 原生支持浅色 / 深色主题与中英双语切换，单进程单端口即可部署运行。</sub>

</div>

---

## 为什么叫 Banyan

榕树从一个主干长起，最后独木成林：一套根系，无数枝叶。这就是全部想法——**一稿多发，一篇稿子长成一片林子**，根是同一套。

今天把同一个想法发到**小红书、X、B站、知乎**，往往意味着四个编辑器、四套字数与标签规则、四种封面比例、四个后台查数据，外加一个笔记软件勉强把一切串起来。**Banyan** 把完整的内容运营闭环放进一个自托管系统里，并且让 AI Agent 能通过 **MCP** 帮你选题、改稿、校验与复盘——但绝不给 Agent 未经确认就擅自发布的自由。

### 五个核心原则

| 原则 | 落地方式 |
| --- | --- |
| **绝不保存平台密码** | Banyan 从不索要或保存任何平台密码，只搭在你自己的浏览器会话、加密存放的官方 API 令牌或社区 MCP 服务之上。 |
| **先填、再确认、后提交** | 没有人的决策，任何内容都不会发出。Agent 代提交需用户逐令牌显式开启（**默认关闭**），仅限 `low`/`medium` 风险平台，高风险平台（如小红书）**永远禁止**。 |
| **事实单一来源** | 平台能力在一张注册表里，内容核心事实在一份母稿里，指标数据在一张时间线快照表里。 |
| **一切可审计** | 每一次人工操作与每一次 MCP 工具调用均完整留痕（`agent_runs` 脱敏轨迹保留 90 天 + `audit_logs` 永久审计）。 |
| **Agent 是一等用户** | 界面里几乎所有能力都对应一个 MCP 工具（`42` 个工具、`5` 类 `banyan://` 资源、`2` 套引导 Prompt），仅把必须由人亲自做的操作（审批 Agent 改稿、高风险平台确认、管理 API 令牌）牢牢留在人工界面。 |

---

## 功能展示

### 1. 一稿多发：三栏内容与平台变体编辑器

在左侧写一份平台无关的**母稿**，在中间为各个平台生成独立**变体**（支持 **X 推文串** 与官方加权字符计数），右侧实时按平台能力表执行校验：标题与正文字数上限、`#标签#` 与 `#标签` 语法、配图数量与比例提示、敏感词与商业词表检查，并提供实时卡片预览。若变体由 AI Agent 通过 MCP 修改，界面会醒目标记并阻断发布，直到你审阅后点击**审核通过**。

<img src="docs/assets/screenshots/zh-CN/editor.webp" alt="Banyan 三栏内容与平台变体编辑器，展示小红书 20 字超限实时拦截、敏感词提醒与 Agent 修改审核横幅" width="100%" />

---

### 2. 先填后发：发布中心与可插拔通道

每次发布任务都会冻结当前已通过校验的发布包，并实时展示跨平台进度。高风险平台默认走**手动发布包**（一键复制标题、按平台格式拼好标签的正文、下载配图与回填帖子链接）或 **Banyan 自带的只预填浏览器扩展（Chromium MV3）**；开放平台可接入 **X 官方 API v2** 或**社区 MCP 服务**。遇到提交超时，目标会进入 `unknown` 状态等待对账或人工核实，绝不盲目重试导致重复发布。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/publish.webp" alt="发布中心界面，展示跨平台进度条与小红书手动发布包一键复制引导" width="100%" />
      <p align="center"><sub><b>发布中心</b> — 实时进度汇总、高风险标识、一键复制发布包与帖子链接回填</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/channels.webp" alt="通道管理界面，展示浏览器扩展、X 官方 API v2 与内置手动通道" width="100%" />
      <p align="center"><sub><b>可插拔通道</b> — Chromium MV3 浏览器扩展配对、X 官方 API v2、社区 MCP 与内置手动通道</sub></p>
    </td>
  </tr>
</table>

---

### 3. 发布日历、选题看板与素材库

在日历上统筹全平台排期与发布节奏，用看板把灵感推进成稿，并把各平台常用的封面、配图、开头钩子与标签组收进同一座可检索素材库。

<img src="docs/assets/screenshots/zh-CN/calendar.webp" alt="发布日历月视图，展示已发布帖子、待发布排期与排期选题" width="100%" />

<p align="center"><sub><b>发布日历</b> — 支持月 / 周 / 列表视图，同一张日历汇聚已发布内容、待发布排期与排期选题，支持直接拖拽改期</sub></p>

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/ideas.webp" alt="五列选题看板，展示评分排序、规则推荐选题与关联草稿及已发布状态" width="100%" />
      <p align="center"><sub><b>选题看板与对标库</b> — 五阶段流转（<code>待筛选 → 已完成</code>）、优先级评分、基于历史数据的规则推荐选题</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/materials.webp" alt="素材库界面，展示按平台比例筛选、图片封面、钩子文案、标签组与模板" width="100%" />
      <p align="center"><sub><b>素材库</b> — 图片、视频、封面、钩子、标签组与模板统一管理，内置平台比例预设与裁切（<code>3:4</code> / <code>9:16</code> / <code>16:9</code> / <code>1:1</code>）</sub></p>
    </td>
  </tr>
</table>

---

### 4. 五维度历史分析与自动化周报

用数据回答“这个话题在哪个平台表现最好”。Banyan 记录 `D+1`、`D+7`、`D+30`、`最新` 多窗口帖子指标与每日账号粉丝增长，缺失数据绝不补零扭曲统计；以**中位互动率（ER）**为核心跨平台对比赢家，自动识别 `3× / 0.3×` 异常爆款或掉量，支持三步 CSV 批量导入与一键回滚，并每周一自动生成可下载 Markdown 的**运营周报**。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/analytics.webp" alt="五维度历史分析界面，展示同一内容跨平台互动率对比与赢家高亮" width="100%" />
      <p align="center"><sub><b>五维度历史分析</b> — 同稿跨平台赢家矩阵、平台箱线图、话题与系列走势、内容形式对比及 CSV 导出</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/report.webp" alt="自动化周报详情页，展示本周发布汇总、各平台中位互动率、粉丝净增与 Markdown 导出" width="100%" />
      <p align="center"><sub><b>自动化周报</b> — 每周一自动汇总发布清单、各平台中位 ER 与粉丝净增，支持结构化阅读与一键导出 Markdown</sub></p>
    </td>
  </tr>
</table>

---

### 5. 为 AI Agent 而生：双向 MCP 与强安全审计

支持 **Claude Code、Codex、Hermes、OpenClaw、Antigravity** 通过本机 `stdio`（`banyan mcp`）或同端口 Streamable HTTP（`/mcp`）直连，并随仓库提供 [`banyan-ops`](skills/banyan-ops/README.md) 运营 Skill。Agent 可自主完成“读历史数据 → 提选题 → 写四平台变体 → 自动校验 → 预填发布”闭环；Banyan 通过细粒度令牌权限、滑动窗口与落库每日确认频控、90 天脱敏 **Agent 运行记录** 以及高风险平台硬拦截（`HIGH_RISK_REQUIRES_UI`），把最终控制权稳稳留在你手中。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/agent-runs.webp" alt="Agent 运行记录界面，展示 MCP 工具调用链与高风险平台 HIGH_RISK_REQUIRES_UI 拦截记录" width="100%" />
      <p align="center"><sub><b>Agent 运行记录</b> — 完整记录每次 MCP 工具调用、耗时、会话 ID 与高风险平台 <code>HIGH_RISK_REQUIRES_UI</code> 实时拦截</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/zh-CN/tokens.webp" alt="API 令牌与 MCP 接入指南界面，展示令牌权限、允许 agent 代提交开关与连接配置" width="100%" />
      <p align="center"><sub><b>API 令牌与 MCP 接入</b> — 权限分级、仅人可切换的「允许 agent 代提交」开关、频控说明与一键接入指南</sub></p>
    </td>
  </tr>
</table>

---

## 支持平台与通道能力

平台规则统一声明在 [`backend/banyan/platforms/registry.py`](backend/banyan/platforms/registry.py) 中。Banyan 的务实边界是：**只自动化平台开放且稳定的部分，高风险平台始终由人亲手点发布。**

| 平台 | 代码 | 支持内容类型 | 风控等级 | 支持发布 / 预填通道 | 规则与特性 |
| --- | --- | --- | --- | --- | --- |
| **小红书** | `xiaohongshu` | 图文动态（`dynamic`）、视频 | `high`（高） | 手动发布包 · 浏览器扩展（自动打开发布页） · 社区 MCP（仅健康检查与数据采集） | 20 字标题校验、1000 字正文、`#标签#` 语法、`3:4` / `9:16` 裁切预设；**严禁 Agent 代提交** |
| **X (Twitter)** | `x` | 动态 / 推文串（`dynamic`）、视频 | `low`（低） | **X 官方 API v2** · 浏览器扩展（预填正文与媒体） · 手动 | 集成 X 官方加权字符计数、多条推文串、`16:9` / `1:1` 裁切预设 |
| **B站** | `bilibili` | 视频、专栏文章、动态 | `medium`（中） | **浏览器扩展**（预填视频媒体/标题/简介/标签、专栏 Markdown→HTML、动态正文） · 社区 MCP · 手动 | 覆盖视频投稿、专栏长文与 B站动态，`16:9` 封面裁切预设 |
| **知乎** | `zhihu` | 长文专栏（`article`）、想法（`dynamic`） | `medium`（中） | 社区 MCP · 浏览器扩展（自动打开发布页） · 手动 | Markdown 长文与短内容校验，标签列表管理 |

> **关于 Banyan 浏览器扩展（Chromium MV3，[`extension/`](extension/README.md)）：**
> 直接运行在你日常登录的 Chrome / Edge 中，通过与 `chrome.*` 解耦的纯 DOM 模块预填发布页，支持 3 MiB 分片流式传输大视频，**绝不代点发布按钮**，也**绝不读取 Cookie**（ESLint 与自动化测试强制约束）。无论后端跑在 Docker、命令行还是桌面端均可配对使用。

---

## 系统架构

一份代码、一个进程、一个端口（`8010`）。Next.js 前端静态导出后由 FastAPI 直接托管，与 `/api/v1`、`/mcp` 及进程内异步 Worker 同进程运行，不依赖 Redis、Celery 或独立 Node 服务。

```mermaid
flowchart LR
    subgraph Clients["客户端与集成"]
        UI["Web 界面 / Electron 桌面端<br/>(Next.js 16 · BoardUI · 明暗主题 · 中英双语)"]
        EXT["Chromium MV3 浏览器扩展<br/>(只预填、绝不代提交)"]
        AGENT["AI Agent<br/>(Claude Code · Codex · Hermes · OpenClaw)"]
    end

    subgraph Core["Banyan 单进程服务 (:8010)"]
        API["FastAPI 入口<br/>静态前端 · /api/v1 · /mcp"]
        SVC["同步业务服务层<br/>规则校验 · 人工闸门 · 历史分析"]
        FLOW["异步编排与进程内 Worker<br/>定时排期 · 预填 · 周报 · Webhook"]
        API --> SVC
        API --> FLOW
        FLOW --> SVC
    end

    subgraph Storage["数据与文件"]
        DB[("SQLite（默认，FTS5）<br/>或 PostgreSQL 16+（tsvector）")]
        MEDIA["本地媒体库与密钥文件"]
    end

    subgraph Channels["可插拔发布通道"]
        MANUAL["手动发布包"]
        XAPI["X 官方 API v2"]
        CMCP["社区 MCP 服务"]
    end

    UI <--> API
    EXT <-->|"配对与轮询"| API
    AGENT <-->|"stdio 或 Streamable HTTP"| API
    SVC --> DB
    SVC --> MEDIA
    FLOW --> MANUAL
    FLOW --> XAPI
    FLOW --> CMCP
```

---

## 快速开始

同一份代码支持三种部署形态，共用相同的界面、REST API 与 MCP 服务：

| 形态 | 数据库 | 空闲资源占用 | 适合人群 |
| --- | --- | --- | --- |
| **Docker** | SQLite（默认）或 PostgreSQL 16+ | 内存约 100–150 MB，空闲 CPU ≈ 0% | 服务器、NAS、家庭实验室、常驻运行 |
| **桌面客户端**（macOS / Windows / Linux · Electron） | SQLite | 托盘常驻约 160–320 MB | 个人创作者；需要直接拉起本机 `stdio` MCP 服务时 |
| **命令行 / 源码运行**（`uv`） | SQLite 或 PostgreSQL | 内存约 100 MB | 开发者与贡献者 |

### 方式一：Docker 一行启动（推荐）

```bash
# 单进程单卷启动（多架构 linux/amd64 + linux/arm64）；加密密钥首次启动自动生成并保存在 /data 卷内
docker run -d --name banyan \
  -p 127.0.0.1:8010:8010 \
  -v banyan-data:/data \
  ghcr.io/gchensy/banyan:latest
```

*（如需本地构建，可先运行 `docker build -t banyan .`，再将镜像名替换为 `banyan`。）*

浏览器打开 **`http://127.0.0.1:8010`**，从 `docker logs banyan` 中查看一次性初始化码，即可创建管理员账号。

<details>
<summary><b>想立即用完整演示数据体验所有功能？</b></summary>

```bash
# 向空数据卷写入演示账号、35 天粉丝增长、多平台内容、选题、素材与对标数据
docker run --rm -v banyan-data:/data -e BANYAN_DEMO_PASSWORD="ChangeMeDemo123!" ghcr.io/gchensy/banyan:latest seed-demo
```

随后启动容器，使用 **`demo`**（管理员）或 **`demo2`**（协作者）登录即可体验全部页面。

</details>

<details>
<summary><b>使用 PostgreSQL 部署（Docker Compose 示例）</b></summary>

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

后续可随时用 `banyan db export` / `banyan db import` 在 SQLite 与 PostgreSQL 之间完整迁移数据，并用 `banyan key rotate` 轮换加密密钥。远程 HTTPS 反向代理与生产加固详见 [`docs/13-部署与客户端.md`](docs/13-部署与客户端.md)。

</details>

### 方式二：从源码本地预览 / 开发

需要 **Python 3.11+**、[**uv**](https://docs.astral.sh/uv/) 与 **Node.js 22+ / pnpm**。

```bash
# 1. 构建前端静态产物
cd web && pnpm install && pnpm build

# 2. 安装后端依赖并生成本地演示数据
cd ../backend && uv sync
BANYAN_DATA_DIR=.preview-data BANYAN_DEMO_PASSWORD="ChangeMeDemo123!" uv run banyan seed-demo

# 3. 单端口同时启动 Web 界面、REST API 与 /mcp
BANYAN_WEB_DIR=../web/out BANYAN_DATA_DIR=.preview-data uv run banyan serve
```

打开 **`http://127.0.0.1:8010`**，使用 `demo` / `ChangeMeDemo123!` 登录。
前端热更新开发可另开终端运行 `cd web && pnpm dev`（`http://127.0.0.1:3010`，自动将 `/api/*` 与 `/mcp` 代理到 `8010`）。

### 方式三：桌面客户端与浏览器扩展

- **桌面客户端（macOS / Windows / Linux）：** 直接从 [GitHub Releases](https://github.com/gchensy/banyan/releases) 下载对应平台安装包（`.dmg` / `.exe` / `.AppImage` / `.deb`），或运行 `scripts/build-desktop.sh` 本地打包（开发态执行 `cd desktop && pnpm install && pnpm start`）。未签名版本首次打开方法详见 [`desktop/README.md`](desktop/README.md)。
- **浏览器扩展（Chrome / Edge MV3）：** 从 [GitHub Releases](https://github.com/gchensy/banyan/releases) 下载 `Banyan-*-extension.zip` 解压（或执行 `cd extension && pnpm install && pnpm build` 生成 `extension/dist/`），在 `chrome://extensions` 中加载已解压扩展，再到 Banyan 的 **设置 → 通道** 完成一键配对。详见 [`extension/README.md`](extension/README.md)。

---

## AI Agent 与双向 MCP

Banyan 内置原生 **MCP Server**（同时支持本机 `stdio` 与同端口 Streamable HTTP `/mcp`，兼容 `2025-03-26` / `2024-11-05` 协议），并随仓库提供 [`skills/banyan-ops/`](skills/banyan-ops/README.md) 运营 Skill：

- **42 个 MCP 工具**：覆盖账号档案、母稿与平台变体、实时规则校验、发布预填与生命周期、五维度历史分析、选题建议、周报生成、素材与对标库管理。
- **5 类 `banyan://` 资源**：`banyan://platforms/capabilities`、`banyan://ideas/inbox`、`banyan://reports/latest`、`banyan://accounts/{id}/profile`、`banyan://contents/{id}`。
- **2 套引导 Prompt**：`draft-variants`（按平台能力起草并校验多平台变体）与 `weekly-review`（结合周报与历史分析输出复盘与下周选题）。
- **默认安全边界**：令牌仅通过环境变量 `BANYAN_TOKEN` 传入（严禁放进命令行参数）；默认频控 `60 req/min`、`20 write/min`、`50 confirm_publish/day`；Agent 修改过的变体强制经人工审阅（`AGENT_EDITS_UNREVIEWED`），高风险平台永远拒绝令牌提交（`HIGH_RISK_REQUIRES_UI`）。

**示例 — 在 Claude Code 中通过 Streamable HTTP 接入（`.mcp.json`）：**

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

查看 **Claude Code、Codex、Hermes、OpenClaw、Antigravity 与 Docker `stdio`** 的完整配置示例及 `banyan-ops` Skill 安装方法：[`skills/banyan-ops/README.md`](skills/banyan-ops/README.md)。

---

## 路线图与现状

| 阶段 | 核心内容 | 当前状态 |
| --- | --- | --- |
| **P0** | 完整架构、数据模型、平台能力表、MCP 与安全合规设计文档（`docs/01`–`13`） | ✅ 已完成 |
| **P1** | 后端骨架与 SQLite/PostgreSQL 双库 CI、三栏编辑器与校验、手动发布闭环、选题看板、对标库、素材库、单进程 Docker 镜像、中英双语明暗主题 | ✅ 已完成并验收 |
| **P2** | Electron 桌面客户端（4 平台 CI 矩阵）、Chromium MV3 只预填浏览器扩展、通道向导、发布日历与排期、素材按平台比例裁切、出站 Webhook、审计日志全量筛选 | ✅ 开发与 CI 全绿*（待实机与商店环境手工验收）* |
| **P3** | PostgreSQL 生产支持与双引擎全文检索（`FTS5` / `tsvector`）、`db export/import` 与 `key rotate`、X 官方 API v2 与社区 MCP 客户端通道、`unknown` 对账、三步 CSV 导入/回滚、五维度历史分析、规则推荐选题、自动化周报 | ✅ 开发与双库自动化验收完成*（待真实平台凭据冒烟）* |
| **P4** | 原生 MCP Server（`stdio` + Streamable HTTP `/mcp`，42 工具 / 5 资源 / 2 Prompt）、Web 端 Agent 运行记录审计、按令牌频控器、随库 `skills/banyan-ops` Skill | ✅ 开发与双库自动化验收完成*（待外部客户端实机联调）* |
| **P5** | 按需扩展：更多平台（微博、抖音、TikTok、Bluesky、Mastodon）、团队审批流、Obsidian/Markdown 导入、浏览器剪藏、社区 Skill 包 | 🔜 按需演进 |

完整分期标准与合并记录见 [`docs/12-路线图.md`](docs/12-路线图.md) 与 [`docs/交接.md`](docs/交接.md)。

---

## 技术栈

| 层级 | 技术选型 |
| --- | --- |
| **后端** | Python 3.11+ · FastAPI · Pydantic v2 · SQLAlchemy 2 · Alembic · Argon2 · Cryptography |
| **数据库** | SQLite（默认，WAL + FTS5）· PostgreSQL 16+（连接池 + `tsvector`） |
| **前端** | Next.js 16（静态导出）· React 19 · TypeScript · Tailwind CSS 4 · TanStack Query & Table · [BoardUI](web/components/BOARDUI-LICENSE) |
| **桌面端与扩展** | Electron + PyInstaller Sidecar（macOS / Windows / Linux）· Chromium Manifest V3（TypeScript · esbuild · Vitest） |
| **AI 与自动化** | 原生 JSON-RPC 2.0 双向 MCP（`stdio` + Streamable HTTP）· 随库 `banyan-ops` Agent Skill |

---

## 文档导航

| 文档 | 内容说明 |
| --- | --- |
| [`docs/README.md`](docs/README.md) | 完整设计文档目录（`01`–`13`，架构、数据模型、API、安全风控与部署的唯一事实来源） |
| [`skills/banyan-ops/README.md`](skills/banyan-ops/README.md) | 中英双语 MCP 客户端接入指南（Claude Code / Codex / Hermes / OpenClaw / Antigravity / Docker）与 `banyan-ops` Skill 安装 |
| [`extension/README.md`](extension/README.md) | Chromium MV3 只预填浏览器扩展的构建、配对与已支持平台预填器说明 |
| [`desktop/README.md`](desktop/README.md) | Electron + PyInstaller 桌面客户端开发、打包与签名指南 |
| [`backend/README.md`](backend/README.md) · [`web/README.md`](web/README.md) | 后端服务与静态导出前端的目录结构与常用命令 |

---

## 参与贡献与许可证

欢迎提交 Issue、Pull Request、平台能力表更新或新的通道 / Skill 建议！
提交代码前请先阅读 [`CLAUDE.md`](CLAUDE.md) 与 [`docs/README.md`](docs/README.md)，了解模块边界、双库可移植 SQL 约束以及本地检查命令（`ruff`、`mypy`、SQLite + PostgreSQL 双库 `pytest`、`pnpm typecheck && pnpm check:i18n && pnpm build`）。

本项目基于 [MIT 许可证](LICENSE) 开源，第三方依赖声明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。各平台名称与商标归其各自所有者，Banyan 与它们没有任何隶属关系。
