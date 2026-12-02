# 08 MCP 与 Agent

## 1. 目标

- Banyan **既是 MCP server 也是 MCP client**：对 agent 来说它是一套工具；对社区 MCP 服务来说它是一个调用方
- agent 能跑完"选题 → 母稿 → 变体 → 校验 → 发布准备 → 数据回流"的整个闭环，**但发不出最后一下**
- agent 做的每件事都可追溯

## 2. 两个方向

```mermaid
flowchart LR
  subgraph agents["AI agent"]
    cc["Claude Code"]
    cd["Codex"]
    hz["Hermes"]
    zc["ZCode"]
  end
  agents -- "MCP：stdio 或 Streamable HTTP<br/>Bearer token + scope" --> server["Banyan MCP server"]
  server --> svc["services（与 REST 共用）"]
  svc -- "MCP client" --> ext["外部 MCP 服务<br/>小红书 MCP 等"]
  svc -- "Publisher / Collector" --> other["MultiPost · 官方 API · 手动"]
```

左边进来的是 agent 的调用，右边出去的是 Banyan 把外部 MCP 服务当通道用。两件事共用 `services/`，所以 agent 的行为和界面完全一致。

## 3. 作为 MCP server

### 3.1 传输与鉴权

| 传输 | 地址 | 适用 |
| --- | --- | --- |
| stdio | `banyan mcp --token $BANYAN_TOKEN` | 本机 agent：Claude Code、Codex、Hermes、ZCode |
| stdio（Docker） | `docker exec -i banyan banyan mcp --token $BANYAN_TOKEN` | 宿主机上的 agent 连容器里的实例 |
| Streamable HTTP | `http://127.0.0.1:8010/mcp` | 远程或容器内的 agent；远程访问经 SSH 隧道或带 HTTPS 的反向代理，**不要直接暴露到公网** |

令牌在"设置 → API 令牌"创建，只显示一次，库中只存哈希。`scopes`：

| scope | 允许 |
| --- | --- |
| `read` | 所有只读工具与 resources |
| `write` | 创建内容、写变体、上传素材、管理选题 / 对标、`prepare_publish` |
| `publish` | `confirm_publish`（仍受 §4 约束） |
| `admin` | 用户、通道、令牌管理 |

每次调用写一行 `agent_runs`（工具名、脱敏后的参数、耗时、结果摘要）；**改变状态**的动作另写 `audit_logs`（`actor_type = agent`）。

### 3.2 工具清单

命名统一 `动词_名词`，参数用 Pydantic 定义，工具描述写清"需要什么 scope、会不会改变状态"。agent 只读描述就应该会用。

| 分组 | 工具 | scope | 改变状态 | 用途 |
| --- | --- | --- | --- | --- |
| 平台 | `get_platform_capabilities` | read | 否 | 返回能力注册表：字数、媒体、标签写法、风险等级。**写变体前必读** |
| 账号 | `list_accounts` · `get_account` | read | 否 | 账号、状态、档案 |
| 账号 | `get_account_analytics` | read | 否 | 增长曲线、平台对比 |
| 账号 | `record_account_snapshot` | write | 是 | 回填一条账号快照 |
| 内容 | `list_contents` · `get_content` | read | 否 | 母稿与变体 |
| 内容 | `create_content` | write | 是 | 从母稿 / 选题创建内容 |
| 内容 | `write_variant` | write | 是 | 写入某平台变体并自动校验 |
| 内容 | `validate_variant` | read | 否 | 只跑校验 |
| 发布 | `prepare_publish` | write | 是 | 创建任务并预填，停在 `ready` |
| 发布 | `confirm_publish` | **publish** | 是 | 提交，受 §4 约束 |
| 发布 | `cancel_publish` | write | 是 | 取消目标 |
| 发布 | `list_publish_jobs` · `get_publish_job` | read | 否 | 状态 |
| 数据 | `get_content_performance` | read | 否 | 一篇内容各平台指标 |
| 数据 | `get_history_analytics` · `get_top_contents` | read | 否 | 各维度分析、Top N |
| 数据 | `record_post_metrics` | write | 是 | 手动回填帖子指标 |
| 数据 | `suggest_topics` | write | 是 | 生成候选选题写入 `inbox` |
| 素材 | `list_materials` · `get_material` · `list_tagsets` · `list_hooks` | read | 否 | |
| 素材 | `upload_material` | write | 是 | 本地路径上传或写入文本素材 |
| 选题 / 对标 | `list_ideas` · `add_idea` · `update_idea` | read / write | 写入时是 | |
| 选题 / 对标 | `list_bookmarks` · `add_bookmark` | read / write | 写入时是 | |
| 系统 | `check_channel_health` | read | 否 | 通道健康 |

### 3.3 Resources

| URI | 内容 |
| --- | --- |
| `banyan://platforms/capabilities` | 平台能力注册表 |
| `banyan://accounts/{id}/profile` | 账号档案：定位、人设、更新频率 |
| `banyan://contents/{id}` | 母稿与变体 |
| `banyan://ideas/inbox` | 待筛选题 |
| `banyan://reports/latest` | 最近一期周报（Markdown） |

### 3.4 Prompts（可选）

- `draft-variants`：给定 `content_id`，先读能力表，再为指定平台各写一版并校验
- `weekly-review`：读周报与 Top / Bottom，输出复盘要点

### 3.5 错误模型

在 MCP 标准错误之上带稳定的 `code`，agent 据此决定下一步：

| `code` | 含义 | agent 该怎么办 |
| --- | --- | --- |
| `VALIDATION_FAILED` | 变体校验不通过，`details` 带问题列表 | 改稿后重试 |
| `CONFIRM_REQUIRED` | 没有 `publish` scope 或未显式确认 | 告诉用户去界面确认 |
| `HIGH_RISK_REQUIRES_UI` | 高风险平台只能在界面提交 | 停下，告知用户 |
| `AGENT_EDITS_UNREVIEWED` | 变体有未经人审的 agent 修改 | 等用户在界面审 |
| `CHANNEL_DOWN` | 通道不可用 | 建议手动通道或修复通道 |
| `RATE_LIMITED` | 超出频控 | 退避 |

## 4. 人在环上的发布

这是整个 agent 设计的核心约束，规则按**平台风险等级 × token scope** 决定 `confirm_publish` 的结果：

| 平台风险等级 | token scope | `prepare_publish` | `confirm_publish` |
| --- | --- | --- | --- |
| 任意 | 无 `publish` | 停在 `ready` | 拒绝：`CONFIRM_REQUIRED` |
| `low`（X、知乎） | `publish` 且请求 `confirmed = true` | 停在 `ready` | **允许**提交，审计记 `confirmed_via = mcp` |
| `medium`（B站） | `publish` 且 `confirmed = true` | 停在 `ready` | 允许，审计额外标记 `agent_direct`，总览可见 |
| `high`（小红书） | 任意 | 停在 `ready` | **一律拒绝**：`HIGH_RISK_REQUIRES_UI`，只能人在界面点 |

两条配套规则：

1. **agent 改过的变体要人审。** `write_variant` 写入后变体 `status = draft` 且 `validation.agent_modified = true`；用户在界面审阅并点"通过"后才变 `approved`。`prepare_publish` 遇到未审的 agent 修改直接拒绝（`AGENT_EDITS_UNREVIEWED`）。
2. **谁确认的必须可查。** 每个目标记录 `confirmed_by` 与 `confirmed_via`（`ui` | `api` | `mcp`），写入 `audit_logs` 的 `publish.confirm`。

`confirmed = true` 这个显式参数的意义是：让 agent 必须在上下文里明确表达"用户已经同意"，而不是因为调用顺序而顺带发布。

## 5. 作为 MCP client

### 5.1 通道配置

`channels` 表中 `kind = mcp` 的记录：

| 字段 | 内容 |
| --- | --- |
| `config_public.transport` | `stdio`（`command` + `args`）或 `http`（`url`） |
| `config_public.tool_map` | 能力到工具名的映射：`publish`、`check_login`、`account_profile`、`post_metrics` |
| `config_public.content_types` | 允许通过该服务发布的内容类型 |
| `config_enc` | 环境变量、令牌等敏感配置（Fernet 密文） |

### 5.2 能力映射

| Banyan 需要 | 典型 MCP 工具 | 用途 |
| --- | --- | --- |
| `check_login` | 登录状态检查 | 账号健康检查 |
| `account_profile` | 用户主页 / 个人信息 | 账号快照采集 |
| `publish` | 发布图文 / 视频 | `submit()` |
| `post_metrics` | 帖子详情 | 帖子指标采集 |

工具名以所接服务的实际列表为准，保存配置时 Banyan 会连接一次做 `tools/list`，把真实工具名填进映射并校验必填项。

### 5.3 信任与安全

- 只连接用户自己添加的服务；stdio 命令在界面上完整展示，保存前需确认
- MCP 服务是**任意代码**（stdio）或**任意远端**（HTTP）：界面明确提示；默认关闭，逐个开启
- 容器形态下拉不起宿主机上的 stdio 服务，所以 Docker 里默认只接 HTTP 传输的 sidecar；stdio 类服务只在桌面客户端与命令行形态可用（见 [13 §5](13-部署与客户端.md#5-本机通道multipost-与-stdio-mcp的网络边界)）
- 工具返回按 JSON Schema 解析，已知字段入库，其余进 `raw`；解析失败不重试，记日志
- 调用超时、并发上限与频控见 §8

### 5.4 示例：接入小红书 MCP 做采集

1. 新建通道，类型 `mcp`，填该服务的启动命令（或地址）与必需的环境变量
2. Banyan 连接，读取工具列表，把登录检查 / 个人信息 / 帖子详情工具映射到 `check_login` / `account_profile` / `post_metrics`
3. 健康检查通过后，勾选"小红书账号"挂接到本地 `accounts`
4. 该账号的 `is_default_collect = true`，每日 `metrics.collect_account` 走这个通道
5. 发布仍走 `manual`（高风险平台禁止 MCP 发布，见 [05 §5.3](05-内容与同步发布.md#53-mcp社区-mcp-服务作为通道)）

## 6. Agent 运营闭环

| 步骤 | agent 做什么 | 工具 | 人做什么 |
| --- | --- | --- | --- |
| 1 选题 | 读选题池、Top / Bottom、对标库，生成候选 | `list_ideas` `get_top_contents` `list_bookmarks` `suggest_topics` | 在看板里筛、排期 |
| 2 母稿 | 由选题创建内容，写母稿 | `create_content` | 改母稿 |
| 3 变体 | 读能力表与账号档案，为每个平台写一版并校验 | `get_platform_capabilities` `get_account` `write_variant` `validate_variant` | 审阅，点"通过" |
| 4 发布准备 | 创建任务，预填到 `ready` | `prepare_publish` | 在发布中心看预填结果 |
| 5 发布 | 低风险平台可代提交；高风险平台告知用户 | `confirm_publish` | 界面确认 |
| 6 回流 | 定期读指标，更新周报 | `get_content_performance` `get_history_analytics` | 看周报 |
| 7 复盘 | 归纳话题 / 形式规律，写回选题池 | `suggest_topics` `add_idea` | 决定下一轮 |

一段典型的用户指令：

> "用 Banyan 把选题池里'Fit once, apply everywhere'这条做成一稿多发，小红书、X、B站、知乎各一版，先给我审。"

agent 的动作：`list_ideas` → `create_content` → `get_platform_capabilities` → 对每个平台 `write_variant` → `validate_variant` → 回报"四版已写好，请审"。用户审完在界面点"准备发布"或让 agent `prepare_publish`。

## 7. 随仓库提供的 skill

`skills/banyan-ops/SKILL.md`，面向 Claude Code / Codex / Hermes / OpenClaw 这类能加载 skill 的 agent，内容：

- 工作流七步与对应工具
- 写任何变体前先读 `banyan://platforms/capabilities`
- 每次 `write_variant` 后必须 `validate_variant`，失败就改，不要跳过
- **永远不要**试图绕过确认；收到 `HIGH_RISK_REQUIRES_UI` 或 `CONFIRM_REQUIRED` 就停下来告诉用户
- 回填数据时标明来源是手动

安装方式与麦田相同：把仓库里的安装指引交给 agent，由它自己放进自己的 skill 目录。

## 8. 频控与滥用防护

| 项 | 规则 |
| --- | --- |
| 调用频率 | 每 token 每分钟 ≤ 60 次；超限返回 `RATE_LIMITED` |
| `write` 类 | 每 token 每分钟 ≤ 20 次 |
| `confirm_publish` | 每 token 每日上限可配（默认 50） |
| 外部 MCP 调用 | 每通道并发 ≤ 2，单次超时默认 120 秒 |
| 留存 | `agent_runs` 保留 90 天；`audit_logs` 永久 |

## 9. 待定事项

- 是否采用 MCP 的 elicitation 让 server 主动向用户要确认：等主流客户端支持后再做，当前靠界面
- 远程 agent 的 OAuth 授权：v1 用静态令牌
