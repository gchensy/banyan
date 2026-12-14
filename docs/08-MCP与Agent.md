# 08 MCP 与 Agent

## 1. 目标

- Banyan **既是 MCP server 也是 MCP client**：对 agent 来说它是一套工具；对社区 MCP 服务来说它是一个调用方
- agent 能跑完"选题 → 母稿 → 变体 → 校验 → 发布准备 → 数据回流"的整个闭环，**但默认发不出最后一下**（代提交是用户逐 token 显式开启的例外，见 §4）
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
  server --> svc["services / flows（与 REST 共用）"]
  svc -- "MCP client" --> ext["外部 MCP 服务<br/>小红书 MCP 等"]
  svc -- "Publisher / Collector" --> other["浏览器扩展 · X 官方 API · 手动"]
```

左边进来的是 agent 的调用，右边出去的是 Banyan 把外部 MCP 服务当通道用。两件事共用同一套业务层（同步的 `services/` 与调用通道的 `flows/`，见 [02 §3](02-系统架构.md#3-后端分层)），所以 agent 的行为和界面完全一致。

## 3. 作为 MCP server

### 3.1 传输与鉴权

| 传输 | 地址 | 适用 |
| --- | --- | --- |
| stdio | `banyan mcp`，令牌从环境变量 `BANYAN_TOKEN` 读取（缺失时退出码 `2`；绝不提供 `--token` 参数；日志全部写 `stderr`，`stdout` 保持纯 JSON-RPC） | 本机 agent：Claude Code、Codex、Hermes、ZCode |
| stdio（Docker） | `docker exec -i -e BANYAN_TOKEN banyan banyan mcp` | 宿主机上的 agent 连容器里的实例 |
| Streamable HTTP | `http://127.0.0.1:8010/mcp`（仅认 `Authorization: Bearer <token>`，永不接受 Cookie 或桌面启动凭据；所有方法校验 `Origin`；支持 `Mcp-Session-Id` 会话生命周期，`DELETE /mcp` 销毁会话，`GET /mcp` 返回 `405`；受 `BANYAN_MCP_HTTP_ENABLED` 开关控制） | 远程或容器内的 agent；远程访问经 SSH 隧道或带 HTTPS 的反向代理，**不要直接暴露到公网** |

令牌不放在命令行参数里，因为命令行会出现在进程列表中。令牌在"设置 → API 令牌"创建，只显示一次，库中只存哈希。`scopes`（实际权限还要和令牌所属用户的角色取交集，见 [03 §8](03-数据模型.md#8-多用户与权限)）：

| scope | 允许 |
| --- | --- |
| `read` | 所有只读工具与 resources |
| `write` | 创建内容、写变体、上传素材、管理选题 / 对标、`prepare_publish` |
| `publish` | 有资格调用 `confirm_publish`；实际能否提交还要看 token 是否开启 `allow_agent_submit`（默认关）和平台风险等级，见 §4 |
| `admin` | 经 REST 做管理类操作：用户、通道（stdio 类 MCP 通道与扩展配对除外）、Webhook、审计查询。MCP 不提供管理类工具；创建令牌、开启代提交只接受人的会话，任何 scope 都做不到 |

每次调用以独立短事务写一行 `agent_runs`（`token_id`、`owner_id`、`mcp_session_id`、工具名、脱敏后的参数、状态 `ok`/`error`/`denied`、`error_code`、耗时、结果摘要，可通过 `GET /api/v1/agent-runs` 查询）；**改变状态**的动作另写 `audit_logs`（`actor_type = agent`）。

### 3.2 工具清单

命名统一 `动词_名词`，参数用 Pydantic 定义，工具描述写清"需要什么 scope、会不会改变状态"，同时随 `tools/list` 返回标准的 MCP `2025-03-26` `annotations`（`readOnlyHint`、`destructiveHint`、`idempotentHint`、`openWorldHint`），方便 Codex / Claude Code 等客户端自动区分只读查询与有副作用调用。agent 只读描述就应该会用。工具名与 REST 资源一一对应，但不要求字面相同（REST 用资源路径，工具用动词）。

| 分组 | 工具 | scope | 改变状态 | 用途 |
| --- | --- | --- | --- | --- |
| 平台 | `get_platform_capabilities` | read | 否 | 返回能力注册表：按内容类型的字数、媒体、标签写法、风险等级。**写变体前必读** |
| 账号 | `list_accounts` · `get_account` | read | 否 | 账号、状态、档案 |
| 账号 | `create_account` · `update_account` | write | 是 | 建手动账号；改档案（定位、更新频率、备注） |
| 账号 | `get_account_analytics` | read | 否 | 增长曲线、平台对比 |
| 账号 | `record_account_snapshot` | write | 是 | 回填一条账号快照 |
| 内容 | `list_contents` · `get_content` | read | 否 | 母稿与变体（含每个变体的 `version`） |
| 内容 | `create_content` · `update_content` | write | 是 | 从母稿 / 选题创建内容；修改母稿 |
| 内容 | `write_variant` | write | 是 | 写入某平台变体并自动校验。必须带读到的 `expected_version`，对不上返回 `VERSION_CONFLICT`，不会覆盖人刚改过的内容 |
| 内容 | `validate_variant` | read | 否 | 只跑校验 |
| 发布 | `prepare_publish` | write | 是 | 创建任务并立即触发到期目标预填，停在 `ready` / `awaiting_manual` / `filling`（绝不提交） |
| 发布 | `confirm_publish` | **publish** | 是 | 提交；默认拒绝，需 `allow_agent_submit`，受 §4 约束 |
| 发布 | `cancel_publish` · `retry_publish` | write | 是 | 取消目标；重试 `failed` 的目标（重新预填，之后仍要确认） |
| 发布 | `reschedule_publish` | write | 是 | 改任务或目标的 `scheduled_at`（只对还没开始预填的目标生效） |
| 发布 | `list_publish_jobs` · `get_publish_job` | read | 否 | 状态 |
| 数据 | `get_content_performance` | read | 否 | 一篇内容各平台指标 |
| 数据 | `get_history_analytics` · `get_top_contents` | read | 否 | 各维度分析、Top N |
| 数据 | `record_post_metrics` | write | 是 | 手动回填帖子指标 |
| 数据 | `get_topic_context` | read | 否 | 选题上下文包（对应 `GET /api/v1/ideas/topic-context`）：活跃账号档案（不含凭据）、Top 5 / Bottom 5 帖子与指标、选题池统计与未完成选题、近期对标库、高表现话题。agent 据此自己想选题，再用 `add_idea` 写入 |
| 数据 | `suggest_topics` | write | 是 | 跑服务端的规则版选题建议，结果写入 `inbox` |
| 数据 | `list_reports` · `get_report` | read | 否 | 周报 |
| 数据 | `generate_report` | write | 是 | 立即生成本周周报 |
| 素材 | `list_materials` · `get_material` · `list_tagsets` · `list_hooks` | read | 否 | `list_tagsets` / `list_hooks` 复用 `services/materials.py` 按 `kind = tagset / hook` 读取文本素材 |
| 素材 | `upload_material` · `update_material` | write | 是 | 写入文本素材、`content_base64` 上传（HTTP / stdio 均支持），或本机 `file_path` 上传（**仅限本机 `stdio` 传输**，HTTP 传 `file_path` 一律 `FORBIDDEN` 以防服务端文件读取）；修改标题、标签、版权 |
| 选题 / 对标 | `list_ideas` · `add_idea` · `update_idea` | read / write | 写入时是 | |
| 选题 / 对标 | `list_bookmarks` · `add_bookmark` · `update_bookmark` | read / write | 写入时是 | `update_bookmark` 用于填拆解（`hook` / `structure` / `takeaway`） |
| 系统 | `check_channel_health` | read | 否 | 读取通道最近一次健康检查的结果（不触发检查；触发检查是 admin 的 REST 操作 `POST /channels/{id}/check`） |

**有意不提供工具的界面能力**（原则 5 的例外）：

- 只接受人的会话的操作（§4.1）：人审变体、创建 stdio 类 MCP 通道、配对浏览器扩展、创建令牌、开启代提交、勾选自动提交、核实结果未知的目标、手动通道回填"已发出"
- 管理与设置：用户、令牌、通道、Webhook、审计日志、词表
- CSV 导入（上传文件、确认列映射、预览，是交互式流程；agent 回填数据用 `record_account_snapshot` / `record_post_metrics`）实现时用一个测试对照 REST 路由表和工具表，新增的界面能力要么有工具，要么进这份例外清单。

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
| `VALIDATION_FAILED` | 变体校验不通过或工具入参不合法，`details` 带问题列表 | 改稿或修正参数后重试 |
| `FORBIDDEN` | 缺少对应 scope（`read` / `write` / `publish`），或在 HTTP 传输上尝试 `file_path` 上传 | 检查令牌 scope 或改用合规入参 |
| `CONFIRM_REQUIRED` | token 未开启 `allow_agent_submit`，或未带 `confirmed = true` | 告诉用户去界面确认 |
| `HIGH_RISK_REQUIRES_UI` | 高风险平台只能由人在界面提交（REST 与 MCP 同样适用） | 停下，告知用户 |
| `HUMAN_ONLY` | 该操作只接受人的会话：审批变体、创建 / 修改 stdio 类 MCP 通道、配对浏览器扩展、创建 token、开启 `allow_agent_submit`、勾选自动提交、核实结果未知的目标、手动通道回填已发出（§4.1） | 停下，告知用户去界面操作 |
| `STALE_PAYLOAD` | 目标预填之后内容已变，确认作废 | 等变体重新人审、重新预填，再等人确认 |
| `VERSION_CONFLICT` | 写变体时带的版本已过期（人或别的调用方刚改过） | 重新 `get_content`，在新版本上改 |
| `AGENT_EDITS_UNREVIEWED` | 变体有未经人审的 agent 修改 | 等用户在界面审 |
| `CHANNEL_DOWN` | 通道不可用 | 建议手动通道或修复通道 |
| `RATE_LIMITED` | 超出频控 | 退避 |

## 4. 人在环上的发布

这是整个 agent 设计的核心约束。**默认情况下 agent 只能把目标推到 `ready`，提交只能由人的会话完成。** 唯一的例外是用户事先、逐 token 显式开启 `allow_agent_submit`（默认关，只能由人的会话开启），此时再按**平台风险等级**决定 `confirm_publish` 的结果。代提交只对会替你提交的通道（`mcp`、`api`）有意义：手动通道与浏览器扩展的目标没有 `ready`，发布本来就由人在平台页面上完成。

| 平台风险等级 | token | `prepare_publish` | `confirm_publish` |
| --- | --- | --- | --- |
| 任意 | 无 `publish` scope | 停在 `ready` | 拒绝：`FORBIDDEN` |
| 任意 | 有 `publish` scope，但 `allow_agent_submit = false`（默认）或未传 `confirmed = true` | 停在 `ready` | 拒绝：`CONFIRM_REQUIRED` |
| `low`（X、知乎） | `publish` + `allow_agent_submit` + 请求带 `confirmed = true` | 停在 `ready` | 允许提交，审计记 `confirmed_via = mcp`（经 REST 则 `api`） |
| `medium`（B站） | 同上 | 停在 `ready` | 允许，审计额外标记 `agent_direct`，总览可见 |
| `high`（小红书） | 任意 | 停在 `ready` | **一律拒绝**：`HIGH_RISK_REQUIRES_UI`，只能人在界面点 |

### 4.1 闸门按"操作者"判定，不按入口

规则实现在 `services/publishing.py` 等业务层，入口层（`routes/`、`mcp/`、`worker.py`）只负责把请求者翻译成一个 `Actor`：**人的会话**（Cookie 会话，或桌面模式下带启动凭据的桌面窗口）或 **token**（Bearer）。同一规则对 REST 与 MCP 一视同仁——否则带 `publish` scope 的 token 直接调 `POST /publish-targets/{id}/confirm` 就能绕过 MCP 层的限制。

| 操作 | 人的会话 | token |
| --- | --- | --- |
| 提交 `ready` 的目标 | 允许（任意风险等级） | 仅上表允许的组合 |
| 审批 / 撤回变体（`approve` / `unapprove`） | 允许 | **拒绝** `HUMAN_ONLY`——否则 agent 可以给自己的改动盖章，绕过 `AGENT_EDITS_UNREVIEWED` |
| 创建 / 修改 stdio 类 MCP 通道 | 允许（需勾选风险确认） | **拒绝** `HUMAN_ONLY`——stdio 通道等于任意命令执行 |
| 配对浏览器扩展 | 允许 | **拒绝** `HUMAN_ONLY`——扩展在你登录了平台的浏览器里运行 |
| 创建 token、开启 `allow_agent_submit` | 允许 | **拒绝** `HUMAN_ONLY`——token 不能给自己或别的 token 提权 |
| 在发布任务上勾选"到点自动提交"（[05 §6](05-内容与同步发布.md#6-排期与日历)） | 允许（仅 `low` 平台） | **拒绝** `HUMAN_ONLY` |
| 核实结果未知的目标（`resolve`：标记已发出 / 未发出） | 允许 | **拒绝** `HUMAN_ONLY`——要人去平台上看过才算数，标错了会导致重复发布 |
| 手动通道回填"已发出"（`manual-done`） | 允许 | **拒绝** `HUMAN_ONLY`——只有亲手发布的人能声明它已经发出 |

### 4.2 配套规则

1. **agent 改过的变体要人审。** `write_variant` 写入后变体回到 `draft`，并在 `content_variants.agent_modified_at` 记下时间（单独一列，不放在每次校验都会重写的 `validation` 里）；校验通过到 `valid`，用户在界面审阅并点"通过"后才变 `approved`，`agent_modified_at` 随之清空。"通过"要带上审阅时的 `version`（`If-Match`）：agent 在人审阅期间又写了一版，版本号对不上，盖章失败（`409 VERSION_CONFLICT`）。`prepare_publish` 只接受 `approved` 的变体，遇到 `agent_modified_at` 非空的直接拒绝（`AGENT_EDITS_UNREVIEWED`）。
2. **谁确认的必须可查。** 每个目标记录 `confirmed_by` 与 `confirmed_via`（`ui` | `api` | `mcp`），写入 `audit_logs` 的 `publish.confirm`。
3. **确认只对当时看到的内容有效。** 目标预填时记录 `payload_sha256`；提交前重新计算，不一致则拒绝（`STALE_PAYLOAD`），目标回到 `pending` 重新预填（见 [03 §5.4](03-数据模型.md#54-publish_targetsstate)）。

关于 `confirmed = true`：它只是让 agent 在上下文里明确表达"用户已经同意"，避免因调用顺序顺带发布，**不是认证手段**——agent 可以自己填它。真正的闸门是人事先开启的 `allow_agent_submit` 与平台风险等级。威胁模型与桌面模式的凭据见 [11 §3](11-安全合规与风控.md#3-权限令牌与审计)。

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
- 容器形态下拉不起宿主机上的 stdio 服务，所以 Docker 里默认只接 HTTP 传输的 sidecar；stdio 类服务只在桌面客户端与命令行形态可用（见 [13 §5](13-部署与客户端.md#5-本机-stdio-mcp-服务与浏览器扩展的网络边界)）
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
| 1 选题 | 读选题上下文，生成候选并写入选题池 | `get_topic_context` `list_ideas` `add_idea` | 在看板里筛、排期 |
| 2 母稿 | 由选题创建内容，写母稿 | `create_content` | 改母稿 |
| 3 变体 | 读能力表与账号档案，为每个平台写一版并校验 | `get_platform_capabilities` `get_account` `write_variant` `validate_variant` | 审阅，点"通过" |
| 4 发布准备 | 创建任务并预填（MCP / API 通道停在 `ready`，扩展与手动通道停在待人发布） | `prepare_publish` | 在发布中心看预填结果，去平台上发布扩展与手动的目标 |
| 5 发布 | 默认停在 `ready` 告知用户；仅当 token 已开启 `allow_agent_submit` 且平台为 `low` / `medium` 时可代提交，`high` 平台永远告知用户 | `confirm_publish` | 界面确认 |
| 6 回流 | 定期读指标，更新周报 | `get_content_performance` `get_history_analytics` | 看周报 |
| 7 复盘 | 归纳话题 / 形式规律，写回选题池 | `get_history_analytics` `get_topic_context` `add_idea` | 决定下一轮 |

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

安装方式：把仓库里的安装指引交给 agent，由它自己放进自己的 skill 目录。

## 8. 频控与滥用防护

| 项 | 规则 |
| --- | --- |
| 调用频率 | 每 token 滑动 60 秒窗口 ≤ `BANYAN_MCP_RATE_LIMIT_PER_MIN`（默认 60 次）；超限返回 `429 RATE_LIMITED`（`details: {bucket: "total", limit, retry_after_s}`） |
| `write` 类 | `write` / `publish` 调用每 token 滑动 60 秒窗口 ≤ `BANYAN_MCP_WRITE_LIMIT_PER_MIN`（默认 20 次）；超限返回 `429 RATE_LIMITED`（`details: {bucket: "write", limit, retry_after_s}`），不消耗 `total` 配额 |
| `confirm_publish` | 每 token 每 UTC 自然日上限 `BANYAN_MCP_CONFIRM_DAILY_LIMIT`（默认 50 次），由只读会话查询库中当日 `agent_runs`（`tool = 'confirm_publish', status = 'ok'`）与 `audit_logs`（`actor_type = 'agent', action = 'publish.confirm'`）的最大值判定，进程重启不会重置计数；超限返回 `429 RATE_LIMITED`（`details: {bucket: "confirm_daily", limit, retry_after_s}`） |
| 外部 MCP 调用 | 每通道并发 ≤ 2，单次超时默认 120 秒 |
| 留存 | `agent_runs` 保留 `BANYAN_AGENT_RUNS_RETENTION_DAYS` 天（默认 90 天），由 `flows/agent_runs.py` 周期清理 tick 执行（先只读预检，空闲不占 SQLite 写锁）；`audit_logs` 永久 |

## 9. 已定事项

- **elicitation**（让 server 主动向用户要确认）：v1 不做，确认一律在界面完成；阶段 P4 结束时看主流客户端的支持情况再评估
- **远程 agent 的 OAuth 授权**：v1 只用静态令牌；搁置到阶段 P5
