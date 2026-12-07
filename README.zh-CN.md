<div align="center">

# Banyan

**开源自托管的多平台自媒体管理系统：一稿成林。**

账号 · 内容 · 同步发布 · 数据分析 · 素材库 · MCP

[English](README.md) · **简体中文**

</div>

> **当前状态：开发初期（路线图 P1）。** 后端骨架已能运行，大部分功能还没做。设计文档在 [`docs/`](docs/README.md)，是最值得先看的东西。

## 为什么叫 Banyan

榕树从一个主干长起，最后独木成林：一套根系，无数枝叶。这就是全部想法——**一稿多发，
一篇稿子长成一片林子**，根是同一套。

## 解决什么问题

今天把同一个想法发到小红书、X、B站、知乎，意味着四个编辑器、四套字数限制、四种标签写法、四个地方查数据，外加一个笔记软件勉强把这一切串起来。Banyan 把这些放进一个自托管的系统里，并且允许 AI agent 通过 MCP 操作它——但不给 agent 未经确认就发布的自由。

| 模块 | 一句话 |
| --- | --- |
| 账号 | 接入账号但不保存密码；看登录健康度和粉丝增长 |
| 内容 | 一份母稿，每个平台一份经过校验的变体，发出前必须人审 |
| 同步发布 | 先填后发：可插拔的发布通道——手动、Banyan 自带的浏览器扩展（只预填）、社区 MCP 服务、X 官方 API |
| 数据分析 | 单篇指标随时间变化、账号增长、"这个话题在哪个平台赢" |
| 素材库 | 图片、封面、钩子、标签组、对标收藏，带使用记录 |
| MCP 与 Agent | Banyan 既是 MCP server（让 agent 跑内容运营闭环），也是 MCP client（社区 MCP 服务变成发布通道） |
| 到处能跑 | 一个进程、一个端口。Docker 镜像、macOS / Windows / Linux 桌面客户端、或纯命令行。默认 SQLite，需要时切 PostgreSQL |

## 原则

1. **不存密码。** Banyan 从不索要平台密码，它搭在某个通道持有的会话之上。
2. **先填、再确认、后提交。** 没有人点"发"，什么都不会发出去。agent 代提交需要用户逐 token 显式开启（默认关），高风险平台永远不行。
3. **事实单一来源。** 一个关于平台或账号的事实只存在一个地方。
4. **一切可审计。** 尤其是 agent 做过的事。
5. **Agent 是一等用户。** 界面里每个能力背后都有一个 MCP 工具，只有少数必须由人亲自做的操作除外（人审、高风险平台的确认、创建令牌）。

## 怎么跑

一份代码，三种形态。界面、REST API、MCP 都在同一个端口上：

```bash
# Docker：一个进程、一个卷，默认 SQLite。
# 密钥在首次启动时生成并保存在卷里；想自己提供见 docs/13 §3.2
docker run -d -p 127.0.0.1:8010:8010 -v banyan-data:/data ghcr.io/gchensy/banyan:latest
# 镜像发布之前，先在本仓库构建，再把上面的镜像名换成 banyan：
docker build -t banyan .
```

| 形态 | 数据库 | 适合 |
| --- | --- | --- |
| Docker | SQLite（默认）或 PostgreSQL | 服务器、NAS、常驻运行 |
| 桌面客户端 · macOS / Windows / Linux（Electron） | SQLite | 个人创作者；能直接拉起本机的 stdio MCP 服务 |
| 命令行 · `uv tool install banyan-platform` | SQLite | 开发者 |

## 技术栈

FastAPI · Pydantic v2 · SQLAlchemy 2 · SQLite（默认）或 PostgreSQL · Next.js 16 · React 19 · Tailwind CSS 4 · BoardUI · Electron

## 文档

从 [`docs/README.md`](docs/README.md) 开始。
配置 AI agent（Claude Code、Codex、Hermes、OpenClaw、Docker）接入 MCP 与安装随仓库提供的 `banyan-ops` skill，见 [`skills/banyan-ops/README.md`](skills/banyan-ops/README.md)。

## 许可证

[MIT](LICENSE)。各平台名称与商标归其所有者，Banyan 与它们没有任何隶属关系。
