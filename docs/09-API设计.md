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
| 幂等 | 创建类 POST 支持 `Idempotency-Key` 头；**创建发布任务必须带** |
| 鉴权 | Web：会话 Cookie（`HttpOnly`、`SameSite = Lax`）+ CSRF 校验（同源 + 双提交 Cookie）；Agent：`Authorization: Bearer banyan_…` + scope |
| 界面 | 生产环境由后端同源托管在 `/`：除 `/api`、`/mcp` 外的路径一律回退到 `index.html`，交给前端路由 |

REST 与 MCP 共用同一套 `services/`，参数名保持一致，方便前端类型与工具 schema 互相印证。

**操作者判定**：请求者在入口层被翻译成 `Actor`——人的会话（Cookie；桌面模式下是带启动凭据的 webview）或 token（Bearer）。"哪些操作只接受人的会话"（审批变体、创建 / 修改 stdio 与 `browser` 通道、创建 token、开启 `allow_agent_submit`、`resolve` 结果未知的目标）以及"token 能否提交"的规则，都在 `services/` 里实现，入口层不各写一份（[08 §4.1](08-MCP与Agent.md#41-闸门按操作者判定不按入口)）。token 触碰这些操作返回 `403 HUMAN_ONLY`；高风险平台的提交返回 `403 HIGH_RISK_REQUIRES_UI`。

## 2. 端点总表

| 资源 | 方法与路径 | 说明 | scope |
| --- | --- | --- | --- |
| 健康 | `GET /health` | 存活、版本、数据库方言；公开无鉴权，供容器健康检查与桌面端等待启动 | — |
| 认证 | `POST /auth/login` · `POST /auth/logout` · `GET /auth/me` · `POST /auth/password` | 会话 | — |
| 用户 | `GET /users` · `POST /users` · `PATCH /users/{id}` | 管理员 | admin |
| API 令牌 | `GET /api-tokens` · `POST /api-tokens` · `PATCH /api-tokens/{id}` · `DELETE /api-tokens/{id}` | 明文只在创建时返回一次；创建与 `PATCH`（含 `allow_agent_submit`）**只接受人的会话**，token 调用 `403 HUMAN_ONLY` | admin |
| 平台 | `GET /platforms` | 能力注册表 | read |
| 账号 | `GET /accounts` · `POST /accounts` · `GET /accounts/{id}` · `PATCH /accounts/{id}` · `DELETE /accounts/{id}` | CRUD | read / write |
| 账号 | `POST /accounts/{id}/check` | 立即健康检查 | write |
| 账号 | `GET /accounts/{id}/snapshots` · `POST /accounts/{id}/snapshots` | 快照查询 / 手动回填 | read / write |
| 账号 | `GET /accounts/{id}/analytics` | 增长与对比 | read |
| 通道 | `GET /channels` · `POST /channels` · `GET /channels/{id}` · `PATCH /channels/{id}` · `DELETE /channels/{id}` | CRUD；创建 / 修改 stdio 类 MCP 通道与 `browser` 通道**只接受人的会话**（返回待确认的命令，需勾选风险确认），token 调用 `403 HUMAN_ONLY` | admin |
| 通道 | `POST /channels/{id}/check` | 健康检查并刷新 `capabilities` | admin |
| 通道 | `GET /channels/{id}/remote-accounts` | 列远端账号（挂接向导第二步） | admin |
| 通道 | `POST /channels/{id}/link` | 把远端账号挂接为本地账号（body：`remote_account_ids[]`） | admin |
| 内容 | `GET /contents` · `POST /contents` · `GET /contents/{id}` · `PATCH /contents/{id}` · `DELETE /contents/{id}` | 母稿 CRUD | read / write |
| 内容 | `PUT /contents/{id}/variants/{platform}` | 写入 / 覆盖变体，自动校验 | write |
| 内容 | `POST /contents/{id}/variants/{platform}/validate` | 只校验 | read |
| 内容 | `POST /contents/{id}/variants/{platform}/approve` · `/unapprove` | 人审；**只接受人的会话**，token 调用 `403 HUMAN_ONLY` | write |
| 发布 | `POST /publish-jobs` | 创建任务（`Idempotency-Key` 必填） | write |
| 发布 | `GET /publish-jobs` · `GET /publish-jobs/{id}` | 列表 / 详情（含 targets） | read |
| 发布 | `POST /publish-jobs/{id}/confirm` | 批量确认（body：`target_ids[]`）。人的会话可用；token 仅在 [08 §4](08-MCP与Agent.md#4-人在环上的发布) 允许的组合下可用 | publish |
| 发布 | `POST /publish-targets/{id}/confirm` · `/cancel` · `/retry` | 单个目标；`confirm` 同上。预填之后内容已变则 `409 STALE_PAYLOAD` | publish / write |
| 发布 | `POST /publish-targets/{id}/manual-done` | 手动通道回填 `post_url` | write |
| 发布 | `POST /publish-targets/{id}/resolve` | 为 `unknown` 的目标给出结果：body `{"outcome": "success", "post_url": "…"}` 或 `{"outcome": "failed"}`；**只接受人的会话** | write |
| 分析 | `GET /analytics/overview` | 总览卡片 | read |
| 分析 | `GET /analytics/contents/{id}/performance` | 一篇内容的跨平台对比 | read |
| 分析 | `GET /analytics/history` | `dimension = platform \| topic \| type \| time`，可带时间范围 | read |
| 分析 | `GET /analytics/top` | `metric`、`window`、`limit` | read |
| 分析 | `GET /analytics/export.csv` | 导出 | read |
| 周报 | `GET /reports` · `GET /reports/{id}` · `POST /reports/generate` | read / write |
| 指标 | `GET /posts/{target_id}/metrics` · `POST /posts/{target_id}/metrics` | 帖子快照查询 / 回填 | read / write |
| 导入 | `POST /metric-imports`（multipart）→ `GET /metric-imports/{id}`（预览）→ `POST /metric-imports/{id}/commit` | CSV 导入三步 | write |
| 素材 | `GET /materials` · `POST /materials`（multipart 或 JSON 文本类）· `GET /materials/{id}` · `PATCH /materials/{id}` · `DELETE /materials/{id}` | CRUD | read / write |
| 素材 | `GET /materials/{id}/file` · `GET /materials/{id}/usages` | 下载 / 使用记录 | read |
| 选题 | `GET /ideas` · `POST /ideas` · `GET /ideas/{id}` · `PATCH /ideas/{id}` · `DELETE /ideas/{id}` · `POST /ideas/{id}/to-content` | | read / write |
| 对标 | `GET /bookmarks` · `POST /bookmarks` · `GET /bookmarks/{id}` · `PATCH /bookmarks/{id}` · `DELETE /bookmarks/{id}` · `POST /bookmarks/{id}/to-idea` | | read / write |
| Webhook | `GET /webhooks` · `POST /webhooks` · `PATCH /webhooks/{id}` · `DELETE /webhooks/{id}` | | admin |
| 审计 | `GET /audit-logs` | 按 actor、action、target 过滤 | admin |
| MCP | `POST /mcp` | Streamable HTTP 入口 | token |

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
    { "platform": "zhihu" }
  ],
  "scheduled_at": null
}
```

```json
{
  "id": "0198a1d0-…",
  "status": "draft",
  "targets": [
    { "id": "0198a1d1-…", "platform": "xiaohongshu", "account": {"display_name": "…"}, "channel": "manual", "state": "validating" },
    { "id": "0198a1d2-…", "platform": "x", "account": {"display_name": "…"}, "channel": "multipost", "state": "filling" }
  ]
}
```

未指定 `account_id` 时取该平台的默认账号；变体未 `approved` 或校验不通过时整个请求 `422 VALIDATION_FAILED`，并指出是哪个平台。

### 确认提交

```http
POST /api/v1/publish-targets/0198a1d1…/confirm
```

```json
{ "state": "submitting", "confirmed_by": "0198…", "confirmed_via": "ui", "confirmed_at": "2026-12-01T12:00:00Z" }
```

### 错误

```json
{
  "error": {
    "code": "CHANNEL_DOWN",
    "message": "通道「我的 MultiPost」不可用，请确认桌面客户端已启动",
    "details": { "channel_id": "0198…", "health": "down" }
  }
}
```

## 4. 文件上传

- 素材：`multipart/form-data`，字段 `file` 与可选 `title` `tags` `license`；上限 `BANYAN_MAX_UPLOAD_MB`
- CSV 导入：同上，返回 `metric_imports.id` 供预览与提交
- 下载 `GET /materials/{id}/file` 走鉴权，不做公开直链；缩略图 `?variant=thumb`

## 5. 轮询与实时

v1 不引入 WebSocket：发布中心每 3 秒轮询 `GET /publish-jobs/{id}`，目标全部进入终态后停止。任务多时再考虑 SSE。

## 6. Webhook

| 事件 | 触发 |
| --- | --- |
| `publish.ready` | 任一目标进入 `ready` 或 `awaiting_manual` |
| `publish.success` · `publish.failed` | 目标进入终态 |
| `publish.unknown` | 目标进入 `unknown`（提交结果未知，需要人核实） |
| `account.expired` | 健康检查失败 |
| `metrics.collected` | 一轮采集完成（按账号聚合，不按帖子刷屏） |
| `report.generated` | 周报生成 |

签名：`X-Banyan-Signature: sha256=<HMAC-SHA256(secret, body)>`，另带 `X-Banyan-Event` 与 `X-Banyan-Delivery`。失败重试 5 次（指数退避），每次投递写一行 `webhook_deliveries`。飞书 / 邮件的适配放在接收端，Banyan 只发通用 JSON。

## 7. 待定事项

- 批量操作端点（批量确认已覆盖；批量更新标签等按需再加）
- 是否为分析接口提供缓存头（数据按天变，可 `Cache-Control: max-age=300`）
