# 09 API 设计

## 1. 约定

| 项 | 内容 |
| --- | --- |
| 前缀 | `/api/v1`；接口文档 `/api/docs`，OpenAPI `/api/openapi.json` |
| 模型 | 所有请求 / 响应由 Pydantic v2 定义；路由只做解析、鉴权、调用 service |
| 错误格式 | `{"error": {"code": "VALIDATION_FAILED", "message": "…", "details": […]}}`；HTTP 状态码语义正确 |
| 分页 | `limit`（默认 20，最大 100）+ `offset`；响应带 `total` |
| 排序 / 过滤 | `sort=field` 或 `sort=-field`；过滤用 query 参数，字段名与列名一致 |
| 时间 | 入参接受 ISO 8601（可带时区），出参一律 UTC |
| 幂等 | v1 只有创建发布任务支持 `Idempotency-Key` 头，而且**必须带**。键存在 `publish_jobs.idempotency_key`：同一用户同一个键再次请求，返回已有的任务（`200`）；请求体不同返回 `409 IDEMPOTENCY_CONFLICT` |
| 并发写 | 变体写入带版本：`PUT` / `DELETE /contents/{id}/variants/{platform}` 与人审 `approve` 要求 `If-Match: <version>`（`3`、`"3"`、`W/"3"` 都接受），没带返回 `428 PRECONDITION_REQUIRED`，版本过期返回 `409 VERSION_CONFLICT`（`details.current_version` 是现在的版本）。变体响应带 `ETag: "<version>"` |
| 鉴权 | Web：会话 Cookie `banyan_session`（`HttpOnly`、`SameSite = Lax`，`BANYAN_COOKIE_SECURE` 时加 `Secure`）。改状态的请求还要带 `X-CSRF-Token` 头，值等于可读 Cookie `banyan_csrf`；它是用 `BANYAN_SECRET_KEY` 对会话 id 做的 HMAC（绑定会话的双提交），对不上返回 `403 CSRF_FAILED`。Agent：`Authorization: Bearer banyan_…` + scope，有效权限 = 用户角色 ∩ scope（[03 §8](03-数据模型.md#8-多用户与权限)），带令牌的请求不用 CSRF 头。两者同时出现时以令牌为准 |
| 路由前的守卫 | 所有请求先校验 `Host` 是否在 `BANYAN_ALLOWED_HOSTS` 里（任意端口），否则 `400 INVALID_HOST`。浏览器发来的改状态请求若带 `Origin`，其主机也必须在白名单里，否则 `403 CROSS_ORIGIN`；这一条连还没有会话的登录、初始化、注册也能保护到。不比较端口，所以开发时 3010 代理到 8010 可用。浏览器扩展的接口（`/api/v1/extension/` 下）不做 Origin 检查：扩展从 `chrome-extension://` 发来的请求要能通过，而这些接口只认配对码或扩展凭据、从不认 Cookie，跨站提交拿不到任何东西，所以这不放宽 CSRF 防护 |
| 常用错误码 | `UNAUTHENTICATED`（401）、`FORBIDDEN`（403，缺 scope 或角色）、`HUMAN_ONLY`（403）、`NOT_FOUND`（404；别人的数据也报 404，不泄露是否存在）、`INVALID_REQUEST`（422，请求体不合法，`details` 列出字段）、`REQUEST_TOO_LARGE` / `FILE_TOO_LARGE`（413）、`UNSUPPORTED_MEDIA_TYPE`（415） |
| 请求体上限 | 读取前就检查：JSON 请求体 ≤ 1 MiB；素材上传 ≤ `BANYAN_MAX_UPLOAD_MB` 加 64 KiB 的 multipart 余量。超出返回 `413 REQUEST_TOO_LARGE`；文件本身超过上限返回 `413 FILE_TOO_LARGE` |
| 界面 | 生产环境由后端同源托管在 `/`：导出里存在的文件按文件返回，其余 `GET` / `HEAD` 路径只要不以静态资源的扩展名结尾（`.js`、`.ico`、`.txt`…）就回退到 `index.html`，交给前端路由；`/api`、`/mcp`、`/_next/` 下永不回退（[10 §10](10-前端设计.md#10-静态导出的约束)） |

REST 与 MCP 共用同一套 `services/`，参数名保持一致，方便前端类型与工具 schema 互相印证。

**操作者判定**：请求者在入口层被翻译成 `Actor`——人的会话（Cookie；桌面模式下是带启动凭据的桌面窗口）或 token（Bearer）。"哪些操作只接受人的会话"（审批变体、创建 / 修改 stdio 类 MCP 通道、配对浏览器扩展、创建 token、开启 `allow_agent_submit`、勾选 `auto_submit`、`resolve` 结果未知的目标、手动通道的 `manual-done`）以及"token 能否提交"的规则，都在 `services/` 里实现，入口层不各写一份（[08 §4.1](08-MCP与Agent.md#41-闸门按操作者判定不按入口)）。token 触碰这些操作返回 `403 HUMAN_ONLY`；高风险平台的提交返回 `403 HIGH_RISK_REQUIRES_UI`。

## 2. 端点总表

| 资源 | 方法与路径 | 说明 | scope |
| --- | --- | --- | --- |
| 健康 | `GET /health` | 存活、版本、数据库方言；公开无鉴权，供容器健康检查与桌面端等待启动 | — |
| 认证 | `POST /auth/login`（body `{"login": 用户名或邮箱, "password"}`；15 分钟内同一客户端地址 + 账号失败 10 次，或同一地址失败 30 次（防撒网式猜密码）后 `429 TOO_MANY_ATTEMPTS`；只按账号计数会让任何人都能故意把别人锁住，所以不这样做）· `POST /auth/logout` · `GET /auth/me`（返回用户与当前 actor：`kind`、`scopes`、`via`）· `POST /auth/password`（成功后该用户的其他会话全部失效） | 会话 | — |
| 认证 | `POST /auth/signup` | 注册；`BANYAN_SIGNUP_MODE = approval` 时建出 `pending` 用户等管理员批准，`closed` 时 `403 SIGNUP_CLOSED`；还没有管理员时 `409 SETUP_REQUIRED` | — |
| 初始化 | `GET /auth/setup` · `POST /auth/setup` | `GET` 返回 `{"needed": bool, "signup_mode": …}`；`POST` 凭启动日志里的一次性初始化码创建首个管理员并直接登录，之后返回 `409 SETUP_DONE` | — |
| 用户 | `GET /users` · `POST /users` · `PATCH /users/{id}` | 管理员；批准注册、停用都是改 `status`。停用会立即结束该用户的全部会话，其令牌随之失效；不能停用或降级最后一个活跃管理员（`409 LAST_ADMIN`） | admin |
| API 令牌 | `GET /api-tokens` · `POST /api-tokens` · `PATCH /api-tokens/{id}` · `DELETE /api-tokens/{id}` | 每个用户管理自己的令牌，admin 用 `?all=true` 可查看所有人的、并可吊销。明文（`banyan_…`）只在创建时返回一次；scope 必须是自己角色 scope 的子集。这组端点**全部只接受人的会话**，token 调用 `403 HUMAN_ONLY` | 人的会话 |
| 本人数据 | `GET /me/export` | 导出自己的全部数据（JSON，[11 §4](11-安全合规与风控.md#4-数据保护)） | read |
| 平台 | `GET /platforms` | 能力注册表 | read |
| 账号 | `GET /accounts` · `POST /accounts` · `GET /accounts/{id}` · `PATCH /accounts/{id}` · `DELETE /accounts/{id}` | CRUD；`PATCH` 里的 `is_default` 设为该平台的默认账号（同平台其他账号自动取消）。响应含安全凭据摘要字段（`has_credentials`、`credential_kind`、`credential_meta`、`credential_expires_at`、`credential_rotated_at`，永不返回明文）。`DELETE` 软删除账号并**立即物理删除** `account_credentials` 与 `account_channels`（保留快照与发布记录） | read / write |
| 账号 | `POST /accounts/{id}/credentials` · `DELETE /accounts/{id}/credentials` | 设置/轮换或物理删除账号的 Fernet 加密凭据（如 X OAuth 2.0 / OAuth 1.0a 令牌）；绝不返回明文，只返回带摘要字段的 `AccountOut`（`DELETE` 返回 `204`） | write |
| 账号 | `POST /accounts/{id}/check` | 立即健康检查（异步执行，不占数据库会话）；检查 `api`/`mcp` 挂接账号并跳过纯手动/扩展账号，更新 `accounts.status`、刷新 `account_channels.capabilities`，转入 `expired` 时入队 `account.expired` Webhook | write |
| 账号 | `GET /accounts/{id}/snapshots` · `POST /accounts/{id}/snapshots` · `DELETE /accounts/{id}/snapshots/{snapshot_id}` | 账号快照分页查询（支持 `since`、`until`、`source` 过滤，走只读会话）/ 手动回填（按 `(account_id, captured_on, source='manual')` `upsert()`，拒绝负数与未来日期，缺数留 `null`）/ 删除手动快照（仅 `source = 'manual'` 可删，否则 `409 NOT_MANUAL`） | read / write |
| 账号 | `GET /accounts/{id}/analytics` | 单账号增长曲线（同日按 `api > mcp > import > manual` 择优）、30 天净增与涨粉率、近 30 天发文数与中位 ER、按周发布节奏及异常提示（`follower_decline_7d` / `inactive_publish` / `missing_snapshots`） | read |
| 账号 | `POST /accounts/{id}/collect` | 立即触发单账号数据采集（异步调用默认采集 `api`/`mcp` 通道，不占库事务；默认遵守 1 小时最小间隔与 3 次连续失败退避，违例返回 `429 COLLECT_RATE_LIMITED`，传 `{"force": true}` 可跳过冷却；无默认采集通道返回 `422 NO_COLLECT_CHANNEL`） | write |
| 账号 | `GET /accounts/{id}/channels` · `PATCH /accounts/{id}/channels/{channel_id}` · `DELETE /accounts/{id}/channels/{channel_id}` | 账号挂在哪些通道上；设默认发布 / 采集通道（`is_default_publish` / `is_default_collect`，每个账号各一个，设为 `true` 会清掉其他的）；解除挂接（没有默认发布通道时回到手动通道） | read / write |
| 通道 | `GET /channels` · `GET /channels/{id}` | 调用者能看到的通道：内置 `manual`（`built_in: true`）、自己建的、共享的。`manageable` 表示调用者能否改它；扩展通道带 `paired_at`、`extension_version`（哈希已剥离）；含脱敏 `config_public`、`has_secrets` 与（仅管理者可见的）`secret_keys`（永不返回密钥明文） | read |
| 通道 | `POST /channels` | 新建通道。`kind = extension` 任何成员可为自己建，返回 `{channel, pairing: {code, expires_at}}`，**只接受人的会话**（`403 HUMAN_ONLY`）。`kind = mcp` / `api` 仅管理员可建，返回 `{channel, pairing: null}`，`config_secrets` 加密存入 `config_enc`；`stdio` MCP 通道**只接受人的会话**（`403 HUMAN_ONLY`）、要求 `acknowledge_stdio_risk: true`（否则 `422 STDIO_RISK_ACKNOWLEDGEMENT_REQUIRED`）并遵循容器禁用策略（`422 MCP_TRANSPORT_DISABLED`）；`http` MCP 地址与自定义 `api_base_url` / `upload_base_url` 均在打开写事务前做 SSRF 校验 | write（扩展）/ admin |
| 通道 | `PATCH /channels/{id}` · `DELETE /channels/{id}` | 改名、停用（`name`、`enabled`）、修改共享开关与 `config_public` / `config_secrets`（仅 `mcp`/`api` 且仅 admin；涉及 `stdio` MCP 通道只接受人的会话，改命令/密钥须 `acknowledge_stdio_risk: true`；改 `http` 地址在写事务前过 SSRF 校验）；删除。内置 `manual` 不能改（`403`）；有发布记录的通道删除返回 `409 CHANNEL_IN_USE` | write（自己的扩展）/ admin |
| 通道 | `POST /channels/{id}/pairing-code` | 给扩展通道重新生成配对码（换浏览器、旧码过期）；旧凭据在新配对完成前一直可用。只接受人的会话 | write（自己的）/ admin |
| 通道 | `POST /channels/{id}/check` | 异步健康检查（不占库事务）：运行 `adapter.health()` 与（对 MCP）`discover_tools()` / `discover_accounts()`，更新通道健康状态与已挂接账号的 `capabilities`，返回 `{channel, health_status, health_error, checked_at, rate_limited, retry_after_s, tools[], remote_accounts[]}` | admin |
| 通道 | `GET /channels/{id}/remote-accounts` | 列远端账号（挂接向导第二步）；member 只能对共享通道调用 | admin，共享通道 write |
| 通道 | `POST /channels/{id}/link` | 把远端账号挂接为调用者自己的本地账号（body：`remote_account_ids[]`）；member 只能挂到 `is_shared` 的通道 | admin，共享通道 write |
| 通道 | `POST /channels/{id}/accounts` | 把调用者已有的本地账号挂到 `extension` / `api` / `mcp` 通道（body：`account_ids[]`，可选 `remote_account_ids`、`is_default_publish`、`is_default_collect`）；内置 `manual` 通道返回 `422 NOT_EXTENSION`；高风险平台挂接 `mcp` 仅用于健康检查与采集，禁止设为默认发布通道（`422 CHANNEL_NOT_ALLOWED`） | write |
| 浏览器扩展 | `POST /extension/pair`（body：`{code, version?}`，返回 `{credential, channel: {id, name}}`；凭据只显示这一次） | 公开接口，配对码就是凭证；错码 `400 INVALID_PAIRING_CODE`，同一来源 15 分钟内错 10 次 `429 TOO_MANY_ATTEMPTS` | 配对码 |
| 浏览器扩展 | `GET /extension/tasks`（领任务，同时刷新通道健康）· `GET /extension/tasks/{id}/media/{n}`（下载素材，`n` 是 `payload.media` 的下标）· `POST /extension/tasks/{id}/filled`（body：`{unfilled[], tab_url?}`）· `POST /extension/tasks/{id}/failed`（body：`{error}`）· `POST /extension/tasks/{id}/published`（body：`{post_url}`） | 只接受扩展的配对凭据（`Authorization: Bearer banyan_ext_…`），只看得到本通道的任务，调不了其他 API（[05 §5.2](05-内容与同步发布.md#52-extensionbanyan-浏览器扩展只预填不提交)）。任务是 `{id, target_id, platform_code, state, scheduled, payload, created_at}`，`scheduled` 标明该目标是否来自排期（`false` 时扩展立即打开发布页，`true` 时先发系统通知、点击后再开页），`payload` 是目标冻结的内容加 `publish_url`、`fields` 与 `scheduled_at`。回报可重复：`filled`、`failed` 对已结束的任务原样返回；`published` 只接受已领或已填的任务（重复回报原样返回），否则 `409` | 扩展凭据 |
| 内容 | `GET /contents` · `POST /contents` · `GET /contents/{id}` · `PATCH /contents/{id}` · `DELETE /contents/{id}` | 母稿 CRUD。`POST` 的 `platforms[]` 为每个平台建一个 `empty` 变体，平台必须支持该 `content_type`（否则 `422 UNSUPPORTED_CONTENT_TYPE`）。`PATCH` 改 `content_type` 等于写了每个变体（重新校验、清空人审、版本加 1）；`status: archived` 归档，`draft` / `published` 恢复（由系统决定是哪个）。列表过滤：`status` `content_type` `platform` `q`，`from_idea=true` 只列由选题转成的内容（选题看板用） | read / write |
| 内容 | `GET /contents/{id}/variants/{platform}` | 读一个变体（带 `ETag`）。变体（这里和内容详情里）带 `targets`：它的发布目标按状态的数目，编辑器页签据此显示"已发 n / 失败 n" | read |
| 内容 | `PUT /contents/{id}/variants/{platform}` | 整体写入变体（`title` `body` `tags` `extra` `media[]`），自动校验；必须带 `If-Match: <version>`。内容还没有这个平台时用 `If-Match: 0` 写入即添加。附件只能是自己的、未删除的图片或视频（否则 `422 INVALID_MEDIA`）；`extra.thread` 必须是字符串数组（`422 INVALID_THREAD`） | write |
| 内容 | `DELETE /contents/{id}/variants/{platform}` | 去掉这个平台；带 `If-Match`，不会删掉别人刚写的版本。已经进过发布任务的变体不能删（`409 VARIANT_IN_USE`） | write |
| 内容 | `POST /contents/{id}/variants/{platform}/validate` | 只校验、不写入：没有 body 时校验已存的变体，带 body（同 `PUT`）时校验编辑器里还没保存的草稿。除了问题列表，还返回按平台规则数的 `word_count` 与拼好标签的 `rendered_body`，编辑器的字数条与预览以它为准 | read |
| 内容 | `POST /contents/{id}/variants/{platform}/approve` · `/unapprove` | 人审；**只接受人的会话**，token 调用 `403 HUMAN_ONLY`。`approve` 要带审阅时看到的版本（`If-Match`），并且当场重新校验并保存结果：不再通过返回 `409 VARIANT_NOT_VALID`（`details` 是校验结果；附件已从素材库删除记为 `media_missing`） | write |
| 发布 | `POST /publish-jobs` | 创建任务（`Idempotency-Key` 必填，没带 `428 IDEMPOTENCY_KEY_REQUIRED`）。任务级 `scheduled_at` 为默认值，每个目标可带自己的 `scheduled_at` 覆盖。新建 `201`，同键同请求 `200` 返回已有任务。拒绝时 `422` 并在 `details.platform` 指出哪个平台：`VALIDATION_FAILED`（变体不是 `approved`）、`AGENT_EDITS_UNREVIEWED`、`NO_DEFAULT_ACCOUNT`、`ACCOUNT_PLATFORM_MISMATCH`、`ACCOUNT_INACTIVE`、`CHANNEL_DISABLED`、`CHANNEL_NOT_ALLOWED`（高风险平台用了会代提交的通道）、`CHANNEL_NOT_LINKED`、`AUTO_SUBMIT_NOT_ALLOWED`、`DUPLICATE_TARGET`；`SCHEDULE_IN_PAST` | write |
| 发布 | `GET /publish-jobs` · `GET /publish-jobs/{id}` · `GET /publish-targets/{id}` | 列表（按 `status` `content_id` 过滤，每项带各状态的目标数 `states`）/ 详情（含 targets；目标的 `payload` 就是手动通道的发布包：标题、按平台转换好的正文、标签字段、推文串、媒体、发布页链接；失败与结果未知带 `error_code` + `error_params`，`error` 只是英文后备，见 [03 §4.D](03-数据模型.md#d-发布)） | read |
| 发布 | `PATCH /publish-jobs/{id}` · `PATCH /publish-targets/{id}` | 改期（`scheduled_at`，日历拖拽用；单目标还可切换 `auto_submit`，只接受人的会话）；只对还没开始预填（`pending`）的目标生效，没有可改期目标时 `409 INVALID_STATE`；token 改期自动清空 `auto_submit` | write |
| 日历 | `GET /calendar` | 按时间区间 `[start, end)`（ISO 8601，最长 93 天，否则 `422 INVALID_RANGE` / `RANGE_TOO_LARGE`）返回 `{timezone, start, end, targets[], ideas[]}`：区间内已发布目标按 `published_at`、其余带排期的目标按 `scheduled_at` 定位（`at` 字段；默认不含已取消，`include_cancelled=true` 可含；可按 `platform` `account_id` `state` 筛选，带 `reschedulable` 与 `waiting_for_review`）；`ideas` 为区间内对应 `BANYAN_TIMEZONE` 日期有 `scheduled_for` 的未放弃选题（`include_ideas=false` 可省略） | read |
| 发布 | `POST /publish-jobs/{id}/cancel` | 取消任务中所有还能取消的目标 | write |
| 发布 | `POST /publish-jobs/{id}/confirm` | 批量确认（body：`target_ids[]`、`confirmed`）。只限 `low` / `medium` 平台的目标，含 `high` 目标时整个请求 `422 HIGH_RISK_REQUIRES_INDIVIDUAL`（高风险平台必须逐个确认）。人的会话可用；token 仅在 [08 §4](08-MCP与Agent.md#4-人在环上的发布) 允许的组合下可用。响应 `{job, stale_target_ids}`：内容已变的目标回到 `pending`，没有提交 | publish |
| 发布 | `POST /publish-targets/{id}/confirm` · `/cancel` · `/retry` | 单个目标；`confirm` 同上（body 可选 `{"confirmed": true}`，token 必须带）。预填之后内容已变则 `409 STALE_PAYLOAD`，目标回到 `pending` 重新预填。状态不对返回 `409 INVALID_STATE`；重试超过 3 次 `409 RETRY_LIMIT` | publish / write |
| 发布 | `POST /publish-targets/{id}/manual-done` | 手动通道回填：body `{"post_url": "…", "published_at": "…"}`，`published_at` 可省略，默认当前时刻，不能在未来（`422 PUBLISHED_IN_FUTURE`）；链接必须是 http(s)（`422 INVALID_POST_URL`）；**只接受人的会话** | write |
| 发布 | `POST /publish-targets/{id}/reconcile` | 立即对 `unknown` 目标调用通道 `reconcile()` 对账（异步、不占库事务）：确认 `published` 则转 `success`（写 `post_url` / `external_id` / `published_at` 及 `publish.success` 审计与 Webhook）；`not_found` / `still_unknown` 记录 `reconcile` 日志并保持 `unknown` 等人工 `resolve`，绝不自动重发；非 `unknown` 状态返回 `409 INVALID_STATE` | write |
| 发布 | `POST /publish-targets/{id}/resolve` | 为 `unknown` 的目标给出结果：body `{"outcome": "success", "post_url": "…"}` 或 `{"outcome": "failed"}`；**只接受人的会话** | write |
| 分析 | `GET /analytics/overview` | 总览：`cards`（Top / Bottom 5、本周最佳平台、话题 `≥ 3` 篇的系列表现 `series`、近 4 周节奏、待采集数）、`this_week`（本周发布与最新读数）、`todo`（待确认、待手动发布并回填、结果未知、近 14 天失败、需要重新登录的账号、该填 / 错过的读数）。周按 `BANYAN_TIMEZONE` 从周一开始，响应带 `timezone` 与 `week_start_date`；返回弱 `ETag` 与 `Cache-Control: private, max-age=60, must-revalidate`（支持 `If-None-Match` → `304`） | read |
| 分析 | `GET /analytics/accounts` | 多账号增长与对比视图（支持 `account_ids`、`platform`、`days` / `since` / `until` 过滤，走只读会话，带 `private` 弱 `ETag` 缓存头）：返回各账号对比卡、按可信度择优的增长曲线、按周发布节奏与汇总异常提示 | read |
| 分析 | `GET /analytics/contents/{id}/performance` | 一篇内容的跨平台对比：每个已发出的目标一行，`window = d7`（默认）\| `d1` \| `d30` \| `latest`；只比比率（ER、点赞率、评论率、收藏率），`best` 标出每个比率的最佳目标（至少两个平台有数才评）；带 `private` 弱 `ETag` 缓存头 | read |
| 分析 | `GET /analytics/history` | 五维历史分析（走只读会话，带 `private` 弱 `ETag` 缓存头）：`dimension = all`（默认返回全部五维）\| `content` \| `platform` \| `topic` \| `format` \| `type` \| `time`，`window = d7`（默认）\| `d1` \| `d30` \| `latest`，`granularity = week` \| `month`，可按 `platform`、`account_id`、`since` / `until` / `days` 过滤。含按内容跨平台对比、按平台总量/均值/中位数/箱线图、按话题/标签/系列表现（`≥ 3` 篇）、按形式（含 `x_thread`）平台×形式热力图、按时间周/月环比趋势、星期×小时热力图（`< 20` 样本守卫）与 3×/0.3× 异常检测 | read |
| 分析 | `GET /analytics/top` | Top / Bottom N 帖子排行（走只读会话，带 `private` 弱 `ETag` 缓存头）：`metric`（默认 `er`，可选 `like_rate` / `comment_rate` / `save_rate` / `views` / `likes` / `comments` / `shares` / `saves`）、`window_kind`（默认 `d7`）、`order`（`top` \| `bottom`）、`platform`、`since`、`until`、`limit`（默认 10，最大 50），排除缺失指标（不补零） | read |
| 分析 | `GET /analytics/export.csv` | 导出（UTF-8 BOM + 防公式注入，带 `private` 弱 `ETag` 缓存头） | read |
| 周报 | `GET /reports` · `GET /reports/{id}` · `GET /reports/{id}/markdown` · `POST /reports/generate` | 周报分页列表（走只读会话，支持 `since` / `until`）、详情（含 `body_md` 与五块结构化 `data`）、Markdown 附件下载（`text/markdown; charset=utf-8`，`Content-Disposition: attachment; filename="banyan-report-YYYY-MM-DD.md"`）、手动生成/重算（可选传周一日期 `period_start`，默认上一完整自然周，按 `(owner_id, period_start)` 走 `upsert()`，写 `report.generated` 审计并入队 `report.generated` Webhook；每周一由 `report.generate` 调度 tick 自动生成） | read / write |
| 指标 | `GET /posts/{target_id}/metrics` · `POST /posts/{target_id}/metrics` · `DELETE /posts/{target_id}/metrics/{snapshot_id}` | 帖子快照查询 / 回填 / 删除录错的手动读数。只有 `success` 的目标能回填（否则 `409 NOT_PUBLISHED`）；缺的数不填（不补零），至少填一个（`422 NO_METRICS`）；`captured_at` 默认当前时刻，决定归入哪个窗口（`CAPTURED_BEFORE_PUBLISH` / `CAPTURED_IN_FUTURE`）；只能删 `manual` 读数（`409 NOT_MANUAL`） | read / write |
| 导入 | `GET /imports` · `GET /imports/{id}` | 查询本人的 CSV 导入批次列表（支持 `kind` / `status` / `account_id` 过滤，走只读会话）与批次详情 | read |
| 导入 | `POST /imports/csv`（multipart，≤ 10 MiB）→ `POST /imports/{id}/preview` → `POST /imports/{id}/commit` | CSV 导入三步：上传自动探测编码（UTF-8 BOM/UTF-8/UTF-16/GB18030）与分隔符并猜测中英文列映射、暂存至 `data_dir/imports/{id}.csv` → 预览校验全量行并标出 `create` / `overwrite` / `error`（返回前 10 行与计数）→ 事务内提交写入（`source = 'import'`）、删除暂存文件并写 `import.committed` 审计 | write |
| 导入 | `POST /imports/{id}/rollback` | 仅删除该批新建的快照（`import_id == batch.id`），状态变 `rolled_back` 并写 `import.rolled_back` 审计；被该批覆盖的既有行保留原 `import_id` 不会被删、旧值不恢复（[04 §5](04-账号与账号分析.md#5-数据采集)） | write |
| 素材 | `GET /materials` · `POST /materials`（multipart 上传文件）· `POST /materials/text`（JSON：钩子、标签组、模板、笔记）· `GET /materials/{id}` · `PATCH /materials/{id}` · `DELETE /materials/{id}` | CRUD；`GET` 的过滤参数：`kind` `tag` `q` `ratio`（如 `3:4`）`min_width` `min_height` `max_duration_s` `license` `source_material_id`。同一文件再传返回已有素材（`200`，`deduplicated: true`），新建是 `201`。响应带 `source_material_id` 与 `crop_meta` | read / write |
| 素材 | `GET /materials/crop-presets` · `POST /materials/{id}/crop` | 平台比例裁切预设列表（可选 `platform` 过滤，未知平台 `422 UNKNOWN_PLATFORM`）；对静态光栅图（JPEG / PNG / WebP）按预设、自定义比例（可选 `focal_x` / `focal_y`）或显式裁切框（`box`，支持 `px` / `normalized`）生成派生素材，返回 `{material, deduplicated}`（新建 `201`，同哈希去重 `200`）。错误码：`NOT_AN_IMAGE`、`UNSUPPORTED_IMAGE_FORMAT`、`INVALID_IMAGE`、`IMAGE_TOO_LARGE`、`INVALID_CROP_REQUEST`、`UNKNOWN_PRESET`、`UNKNOWN_PLATFORM`、`INVALID_RATIO`、`INVALID_CROP_BOX`、`TOO_MANY_TAGS`（均为 `422`）及 `FILE_TOO_LARGE`（`413`） | read / write |
| 素材 | `GET /materials/{id}/file` · `GET /materials/{id}/usages` | 下载 / 使用记录 | read |
| 选题 | `GET /ideas` · `POST /ideas` · `GET /ideas/{id}` · `PATCH /ideas/{id}` · `DELETE /ideas/{id}` · `POST /ideas/{id}/to-content` · `GET /ideas/topic-context` · `POST /ideas/suggest` | 列表按 `status` `topic` `q` 过滤，分数高的在前（未评分在后），默认一页 100 条给看板用；状态可任意改；`to-content` 的 body 是 `{content_type, platforms[]}`，返回新内容（[07 §7](07-素材库与选题.md#7-选题池)）；`topic-context` 走只读会话返回供 agent 选题的有界上下文包（活跃账号档案且绝不含凭据、近 `days` 天 Top 5 / Bottom 5 帖子与窗口指标及 ER、选题池按状态计数与近期未完成选题、近期对标收藏含拆解字段、高表现话题含发文数/中位 ER/距上次覆盖天数，参数 `window` `days` `ideas_limit` `bookmarks_limit` `topics_limit`）；`suggest` 运行纯规则选题引擎（高 ER 话题 × 近 `lookback_days`（默认 60）天未覆盖 × 活跃账号档案/平台匹配），去重已有未完成选题后写入 `inbox`（不自动排期）、记录 `idea.suggested` 审计，可选 `dry_run: true` 预览（[06 §5](06-历史分析.md#5-洞察卡片总览页)） | read / write |
| 对标 | `GET /bookmarks` · `POST /bookmarks` · `GET /bookmarks/{id}` · `PATCH /bookmarks/{id}` · `DELETE /bookmarks/{id}` · `POST /bookmarks/{id}/to-idea` | 列表按 `status` `platform` `topic` `q` 过滤；同一链接重复收藏 `409 BOOKMARK_EXISTS`；摘录超过 2000 字 `422 EXCERPT_TOO_LONG`；填拆解自动转 `analyzed`；`to-idea` 幂等（[07 §8](07-素材库与选题.md#8-对标库)） | read / write |
| 词表 | `GET /wordlists/{list}` · `PUT /wordlists/{list}` | `list` 为 `sensitive` 或 `commercial`；`PUT` 整表替换（body：`terms[]`，去首尾空白、不分大小写去重，每个 ≤ 100 字、每表 ≤ 2000 个）；响应 `{name, terms}` | read / write |
| Webhook | `GET /webhooks` · `POST /webhooks` · `GET /webhooks/{id}` · `PATCH /webhooks/{id}` · `DELETE /webhooks/{id}` · `POST /webhooks/{id}/rotate-secret` · `POST /webhooks/{id}/test` · `GET /webhooks/{id}/deliveries` | 实例级出站 Webhook 管理（仅管理员）。`POST` 未传 `secret` 时自动生成（`whsec_…`），明文仅在创建与 `rotate-secret` 时返回一次，列表与详情只返回 `has_secret: true`；`url` 在写入与每次发送前都过 SSRF 校验（`422 INVALID_WEBHOOK_URL` / `WEBHOOK_URL_BLOCKED`）；`test` 走 `flows/` 立即发送 `webhook.test`（不占库事务），写入投递记录并返回结果；`deliveries` 走只读会话分页查询（可按 `event`、`success` 过滤）；删除级联清理投递记录 | admin |
| 审计 | `GET /audit-logs` | 走只读会话分页查询（默认 `limit=50`，最大 100，按 `created_at` 倒序）。过滤参数：`actor_type`（`user` \| `agent` \| `system`）、`actor_id`（UUID）、`action`（精确匹配）、`action_prefix`（前缀匹配，如 `publish.`、`webhook.`）、`target_type`、`target_id`、`job_id`（发布任务 UUID，同时返回该 `publish_job` 及旗下全部 `publish_target` 的审计记录）、`since` / `until`（`created_at` 闭区间 `[since, until]`，ISO 8601 入参按 UTC 比较，`since > until` 返回 `422 INVALID_RANGE`）。所有发布类审计（`publish.*`）以及指向 `publish_target` 的指标审计（`metrics.recorded` / `metrics.deleted`）均在 `meta` 里带上 `job_id`（字符串 UUID，不含密钥与正文），方便任务与审计双向追溯 | admin |
| Agent 调用 | `GET /agent-runs` · `GET /agent-runs/{id}` | 走只读会话分页查询（默认 `limit=50`，最大 100，按 `created_at` 倒序）。`member` 仅可见本人记录（`owner_id == actor.user_id`），`admin` 可见全部记录；详情越权返回 `404`。过滤参数：`owner_id`、`token_id`、`mcp_session_id`、`tool`、`status`（`ok` \| `error` \| `denied`）、`since` / `until`（`created_at` 闭区间 `[since, until]`，`since > until` 返回 `422 INVALID_RANGE`）。`arguments` 已按 [03 §4.F](03-数据模型.md#f-集成与运维) 脱敏，默认保留 90 天 | read |
| MCP | `POST /mcp` · `GET /mcp` · `DELETE /mcp` | Streamable HTTP 入口（不在 `/api/v1` 前缀下，兼容 MCP `2025-03-26` / `2024-11-05`，受 `BANYAN_MCP_HTTP_ENABLED` 控制）：仅接受 `Authorization: Bearer <token>`（永不接受 Cookie 或桌面启动凭据）；所有方法若带 `Origin` 均须命中白名单（无 `Origin` 的非浏览器客户端放行）；`POST` `initialize` 签发绑定到令牌的 `Mcp-Session-Id`，`DELETE /mcp` 终止会话，`GET /mcp` 返回 `405` | token |

## 3. 关键示例

### 创建发布任务

```http
POST /api/v1/publish-jobs
Idempotency-Key: 0198a1c2-…-draft-2026-12-01
Content-Type: application/json
```

```json
{
  "content_id": "0198a1c2-…",
  "targets": [
    { "platform": "xiaohongshu" },
    { "platform": "x" },
    { "platform": "bilibili", "account_id": "0198a1c3-…" },
    { "platform": "zhihu", "channel_id": "0198a1c5-…", "auto_submit": false }
  ],
  "scheduled_at": null
}
```

```json
{
  "id": "0198a1d0-…",
  "status": "active",
  "targets": [
    { "id": "0198a1d1-…", "platform": "xiaohongshu", "account": {"display_name": "…"}, "channel": "manual", "state": "pending" },
    { "id": "0198a1d2-…", "platform": "x", "account": {"display_name": "…"}, "channel": "extension", "state": "pending" }
  ]
}
```

任务状态由目标汇总（[03 §5.3](03-数据模型.md#53-publish_jobsstatus)）：有未到的 `scheduled_at` 时是 `scheduled`，否则创建后即为 `active`。目标刚创建时都是 `pending`，由 worker 推进。

未指定 `account_id` 时取该平台的默认账号（`accounts.is_default`），没有默认账号则 `422`；未指定 `channel_id` 时按 [05 §5.6](05-内容与同步发布.md#56-通道选择策略) 选择。变体不是 `approved` 时整个请求 `422 VALIDATION_FAILED`，并指出是哪个平台。`auto_submit` 只对 `low` 平台、只在人的会话里可以为 `true`，否则 `403 HUMAN_ONLY` 或 `422`。

### 确认提交

```http
POST /api/v1/publish-targets/0198a1d1…/confirm
```

```json
{ "state": "submitting", "confirmed_by": "0198…", "confirmed_via": "ui", "confirmed_at": "2026-12-01T12:00:00Z" }
```

### 裁切素材

```http
POST /api/v1/materials/0198a1c2…/crop
Content-Type: application/json
```

```json
{
  "preset": "xiaohongshu_3_4",
  "focal_x": 0.5,
  "focal_y": 0.4,
  "title": "封面（小红书 3:4）"
}
```

```json
{
  "material": {
    "id": "0198a1e0-…",
    "kind": "image",
    "title": "封面（小红书 3:4）",
    "width": 900,
    "height": 1200,
    "source_material_id": "0198a1c2-…",
    "crop_meta": {
      "mode": "preset",
      "preset": "xiaohongshu_3_4",
      "platform": "xiaohongshu",
      "ratio": "3:4",
      "box": { "x": 350, "y": 0, "width": 900, "height": 1200 },
      "source_width": 1600,
      "source_height": 1200,
      "focal": { "x": 0.5, "y": 0.4 }
    }
  },
  "deduplicated": false
}
```

### 错误

```json
{
  "error": {
    "code": "CHANNEL_DOWN",
    "message": "通道「我的 Chrome 扩展」不在线，请打开装了扩展的浏览器",
    "details": { "channel_id": "0198…", "health": "down" }
  }
}
```

## 4. 文件上传

- 素材：`multipart/form-data`，字段 `file` 与可选 `title` `tags`（逗号分隔，中英文逗号都行，最多 50 个）`license` `license_expires_on` `source_url`；上限 `BANYAN_MAX_UPLOAD_MB`。类型按文件字节识别（[07 §3](07-素材库与选题.md#3-上传与处理)）
- CSV 导入：`POST /api/v1/imports/csv`（`multipart/form-data`，字段 `file` 及可选 `kind` / `account_id` / `platform_code`，上限 10 MiB），暂存至私有目录 `data_dir/imports/{id}.csv`，返回 `import_id`、编码、分隔符、表头、猜测映射与样例行；提交成功后立即删除暂存文件
- 下载 `GET /materials/{id}/file` 走鉴权，不做公开直链；缩略图 `?variant=thumb`（最长边 512 的 WebP，只有图片有）。响应带 `X-Content-Type-Options: nosniff` 与 `Content-Security-Policy: default-src 'none'; sandbox`，浏览器不会把存下的文件当网页执行

## 5. 轮询与实时

v1 不引入 WebSocket：发布中心每 3 秒轮询 `GET /publish-jobs/{id}`，目标全部进入终态后停止。任务多时再考虑 SSE。

## 6. Webhook

Webhook 为实例级配置，仅管理员（`admin` 角色且 token 具备 `admin` scope）可读写；所有增删改、轮换密钥与测试操作均记入 `audit_logs`（不记录密钥明文）。

| 事件 | 触发 |
| --- | --- |
| `publish.ready` | 任一目标进入 `ready` 或 `awaiting_manual`（等待人确认或手动发布） |
| `publish.success` | 目标进入 `success`（自动提交成功、手动回填、扩展回收链接或人工核实成功） |
| `publish.failed` | 目标进入 `failed`（预检失败、通道拒绝/预填失败、扩展离线或人工核实未发布） |
| `publish.unknown` | 目标进入 `unknown`（提交超时或中断，结果未知，需要人核实） |
| `account.expired` | 账号健康检查失败从非 `expired` 转入 `expired` 时触发；`data` 含 `account_id`、`platform`、`handle`、`display_name`、`status`、`previous_status`、`channel_id`、`channel_kind`、`error`（不含密钥） |
| `metrics.collected` | 一轮自动或手动数据采集完成（`metrics.collect_account` 或 `metrics.collect_post`）；`data` 含 `scope`（`account` \| `post`）、`account_id`、`platform`、`source`、`metrics` 及对应日期/窗口/目标标识，不含密钥或帖子正文 |
| `report.generated` | 周报生成完成（手动 `POST /reports/generate` 或周一 `report.generate` 自动任务）；`data` 含 `report_id`、`owner_id`、`period_start`、`period_end`、`created_at` 与结构化 `summary`（发布数、平台数、异常数、待采集数、下周计划数、最佳内容摘要），不含密钥或帖子正文 |

另保留 `webhook.test` 专供 `POST /api/v1/webhooks/{id}/test` 使用（不在 `events` 订阅白名单里，且即使 Webhook 处于 `enabled = false` 也可发起测试）。

**载荷格式**：通用 JSON（飞书 / 邮件等适配放在接收端），仅含标识、平台、账号元数据、状态、链接与错误码/摘要，**不包含帖子正文**（与 [11 §4](11-安全合规与风控.md#4-数据保护) 一致）：

```json
{
  "id": "0198a1f0-…",
  "event": "publish.success",
  "occurred_at": "2026-12-04T10:00:00Z",
  "data": {
    "target_id": "0198a1d1-…",
    "job_id": "0198a1d0-…",
    "content_id": "0198a1c2-…",
    "content_title": "开源周报",
    "platform": "x",
    "account_id": "0198a1c3-…",
    "account_handle": "@banyan_demo",
    "account_display_name": "Banyan Demo",
    "channel_kind": "manual",
    "state": "success",
    "filled_url": null,
    "post_url": "https://x.com/banyan_demo/status/42",
    "published_at": "2026-12-04T10:00:00Z",
    "error_code": null,
    "error": null
  }
}
```

**请求头与签名**：

- `Content-Type: application/json; charset=utf-8`
- `X-Banyan-Event: <事件名>`
- `X-Banyan-Delivery: <delivery_id>`（与载荷 `id` 相同；同一事件对该 Webhook 的多次重试保持不变，供接收端幂等去重）
- `X-Banyan-Timestamp: <unix 秒>`（每次尝试重新生成，接收端应拒绝与当前时间相差超过 5 分钟的请求防重放）
- `X-Banyan-Signature: sha256=<HMAC-SHA256(secret, f"{timestamp}." + raw_body_bytes)>`

**投递与重试**：

- 业务事件在原事务内入队 `webhook.deliver` 任务，由 worker 异步发送；**绝不在数据库事务中发起网络请求**。
- 单次请求超时 10 秒，响应体最多读取 4 KiB（防恶意大响应耗尽内存）。
- HTTP `2xx` 视为成功；HTTP `4xx` / `5xx`、连接错误与超时最多重试 5 次（`max_attempts = 6`，指数退避 30s / 60s / 120s / 240s / 480s）。
- SSRF 拦截与 HTTP `3xx` 重定向（Webhook 投递**不跟随重定向**）直接判定失败且不再重试；任务执行前若 Webhook 已被删除或停用则跳过发送。每次尝试写一行 `webhook_deliveries`。
- Webhook 地址的 SSRF 防护细则见 [11 §8](11-安全合规与风控.md#8-安全开发生命周期)。

## 7. 已定事项

- **批量操作端点**：v1 只有批量确认；其他批量操作搁置，按需再加
- **分析接口缓存头**：阶段 P3 已落地——全部用户态分析只读接口（`/analytics/*` 与 `/accounts/{id}/analytics`）返回弱 `ETag`、`Cache-Control: private, max-age=60, must-revalidate`、`Vary: Cookie, Authorization`，匹配 `If-None-Match` 返回 `304 Not Modified`；严格使用 `private` 防止跨用户共享代理缓存
