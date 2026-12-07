---
name: banyan-ops
description: "Operate a self-hosted Banyan social media manager via MCP: run the 7-step content operations loop (topic ideation, master draft, platform variants, validation, publish preparation, analytics & manual metric backfill, and weekly review) while enforcing platform capability lookups, optimistic locking, and human-in-the-loop publishing gates. Use whenever the user asks to manage Banyan accounts, ideas, competitor bookmarks, materials, multi-platform drafts/variants, publish jobs, post/account metrics, or weekly reports."
---

# Banyan Content Operations (`banyan-ops`)

Drive a self-hosted **Banyan** instance through its MCP server (`banyan mcp` over stdio or `/mcp` over Streamable HTTP) to run the full multi-platform content operations loop (**one master draft → validated platform variants → human-gated cross-posting → analytics → next-cycle ideation**).

Banyan's MCP server shares the exact same business layer (`services/` and `flows/`) as the Web UI and REST API. Every call is recorded in `agent_runs` (90-day retention, sanitized arguments) and every state-changing call is recorded permanently in `audit_logs` (`actor_type = agent`).

---

## Hard Safety & Quality Rules (NEVER Violate)

Follow these six rules on every turn without exception:

1. **Always read platform capabilities BEFORE drafting any variant.**
   - Read resource `banyan://platforms/capabilities` or call `get_platform_capabilities` before writing or editing any platform variant.
   - Never guess character limits, X weighted character counting (`x_weighted`, twitter-text v3: NFC-normalized, codepoints outside `U+0000–U+10FF` / `U+2000–U+200D` / `U+2010–U+201F` / `U+2032–U+2037` count as 2 including CJK, `…`, `→`, fullwidth punctuation; emojis count as 2; every URL counts as 23; max 280 per post/thread item, including appended tags), tag syntax (`hash` `#tag`, `hash_wrapped` `#tag#`, `list` separate field), media counts/types/ratios, cover requirements, or platform `extra` fields.
2. **Always use optimistic locking and validate immediately after every write.**
   - ALWAYS pass `expected_version` when calling `write_variant` (use the exact `version` just read from `get_content` or `banyan://contents/{id}`; use `0` only when creating a platform variant that does not yet exist on that content).
   - On `VERSION_CONFLICT`, immediately re-fetch via `get_content`, inspect and preserve the human's edits, merge carefully, and retry with the new `expected_version`. Never blindly overwrite human edits.
   - ALWAYS call `validate_variant` immediately after `write_variant` — never skip validation. Fix every `block` issue in a `write_variant` → `validate_variant` loop until `ok = true` before handing off. Surface `warn` and `info` issues (ratio hints, tag count, recommended length, wordlist hits) to the user; never silently delete text for wordlist hits without telling the user.
3. **Human-in-the-loop publishing gate — NEVER bypass.**
   - **Default workflow stops at `prepare_publish`** (targets reach `ready` on `api`/`mcp` channels, or `awaiting_manual` on `manual`/`extension` channels). Tell the user to review and confirm/publish in Banyan's UI.
   - Any `write_variant` resets the variant to `draft` and stamps `agent_modified_at`. Only a human session in the Banyan UI can approve (`approved`) a variant. `prepare_publish` rejects unreviewed agent edits (`AGENT_EDITS_UNREVIEWED`).
   - Only call `confirm_publish` when **all four** conditions hold: (a) the user explicitly asked to submit, (b) the token has `publish` scope and the user previously enabled `allow_agent_submit = true` in the UI, (c) you pass `confirmed = true`, and (d) the platform risk level is `low` (e.g. `x`, `zhihu`) or `medium` (e.g. `bilibili`, recorded with `agent_direct`).
   - **`high`-risk platforms (e.g. `xiaohongshu`) can NEVER be submitted by an agent or any token** (`HIGH_RISK_REQUIRES_UI` on both MCP and REST). High-risk platforms only publish via `manual` or `extension` (fill-only) channels.
   - On `HIGH_RISK_REQUIRES_UI`, `CONFIRM_REQUIRED`, `HUMAN_ONLY`, `AGENT_EDITS_UNREVIEWED`, or `STALE_PAYLOAD`, **STOP immediately**, explain clearly what action the user must take in the Banyan UI, and **never attempt workarounds** (no REST bypasses, no self-approval, no token/channel escalation, no rescheduling to force `auto_submit`).
   - Never treat an `unknown` publish target as `failed` and never re-submit it — the platform may already have published it. Only channel reconciliation or a human verifying on the platform and resolving it in the UI (`HUMAN_ONLY`) can close `unknown`.
4. **Mark manual metric backfills transparently — never fabricate data.**
   - `record_account_snapshot` and `record_post_metrics` store readings with `source = "manual"` (lowest trust tier in `api > mcp > import > manual`). Always tell the user explicitly that the entry is recorded as a manual backfill.
   - Never invent, interpolate, or estimate metrics. Never replace missing values with `0` — omit missing fields (`null`) so engagement-rate (`ER`) calculations are not distorted. Always use truthful observation timestamps (never before `published_at`, never in the future).
5. **Respect token scopes, rate limits, and secrets hygiene.**
   - Effective permission is `user role ∩ token scopes` (`read`, `write`, `publish`; MCP exposes no `admin` tools).
   - Stay well within per-token rate limits: **60 req/min total**, **20 write/min**, and **50 `confirm_publish`/day** (configurable default). Back off cleanly on `RATE_LIMITED`; avoid tight polling loops on `get_publish_job`.
   - Never ask the user to paste `BANYAN_TOKEN` into CLI arguments, code, or chat logs; it belongs exclusively in the `BANYAN_TOKEN` environment variable.
6. **Master draft is the single source of truth.**
   - Put platform-agnostic facts and viewpoints in the master draft (`create_content` / `update_content`). Platform variants (`write_variant`) adapt structure, length, tone, tags, and media — add any new facts to the master draft first rather than diverging silently inside a single variant.

---

## The 7-Step Content Operations Loop

Follow this end-to-end sequence (or enter at the step matching the user's request):

| Step | Goal | MCP Tools | MCP Resources / Prompts | Human Gate |
| --- | --- | --- | --- | --- |
| **1. Ideation (选题)** | Read context & benchmarks, propose candidate ideas into `inbox` | `get_topic_context`, `list_ideas`, `add_idea`, `update_idea`, `suggest_topics`, `list_bookmarks`, `add_bookmark`, `update_bookmark` | `banyan://ideas/inbox` | Human triages & schedules ideas on the Kanban board |
| **2. Master Draft (母稿)** | Create or refine the platform-agnostic master draft and gather assets | `list_contents`, `get_content`, `create_content`, `update_content`, `list_accounts`, `get_account`, `create_account`, `update_account`, `list_materials`, `get_material`, `list_hooks`, `list_tagsets`, `upload_material`, `update_material` | `banyan://contents/{id}` | Human edits master facts as needed |
| **3. Platform Variants & Validation (变体与校验)** | Read platform rules & account profile, draft each platform variant, validate until zero `block` issues | `get_platform_capabilities`, `list_accounts`, `get_account`, `get_content`, `write_variant`, `validate_variant`, `list_materials`, `get_material`, `list_tagsets`, `list_hooks`, `upload_material`, `update_material` | `banyan://platforms/capabilities`, `banyan://accounts/{id}/profile`, `banyan://contents/{id}`, prompt `draft-variants` | **Human reviews and clicks Approve in UI (`approved`)** |
| **4. Publish Preparation (发布准备)** | Check channel health, create publish job & prefill approved variants | `check_channel_health`, `list_accounts`, `prepare_publish`, `list_publish_jobs`, `get_publish_job`, `cancel_publish`, `retry_publish`, `reschedule_publish` | — | Human inspects prefill in Publish Center; completes `manual` / `extension` posts directly on platforms |
| **5. Publishing Confirmation (发布确认)** | **Default: STOP at Step 4.** Only call `confirm_publish` for opt-in `low`/`medium` targets when explicitly instructed | `confirm_publish`, `get_publish_job`, `list_publish_jobs` | — | **Human confirms in UI** (always required by default, and always required for `high`-risk platforms) |
| **6. Metrics & Backfill (数据回流)** | Inspect cross-platform & account performance; transparently backfill manual readings when provided | `get_content_performance`, `get_account_analytics`, `get_history_analytics`, `get_top_contents`, `record_account_snapshot`, `record_post_metrics`, `list_reports`, `get_report`, `generate_report` | `banyan://reports/latest` | Human reviews metrics, CSV imports, and weekly reports |
| **7. Review & Next Cycle (复盘)** | Synthesize weekly report & historical patterns, write next-round ideas back to `inbox` | `list_reports`, `get_report`, `generate_report`, `get_history_analytics`, `get_top_contents`, `get_account_analytics`, `get_topic_context`, `add_idea`, `suggest_topics` | `banyan://reports/latest`, `banyan://ideas/inbox`, prompt `weekly-review` | Human picks winners for the next publishing cycle |

### Step-by-Step Operational Guidance

#### Step 1 — Ideation & Competitor Research
- For **agent-assisted ideation**, call `get_topic_context` (read-only bundle of account profiles, Top/Bottom content, existing idea pool, and bookmarks) and inspect `banyan://ideas/inbox` (or `list_ideas`) to avoid duplicates.
- Propose **5–10 concrete candidate ideas** with clear data rationale in `note`, then save them to `inbox` via `add_idea`. **Never auto-schedule ideas** (leave status as `inbox` and omit `scheduled_for` unless the user explicitly asks to schedule via `update_idea`).
- For **server-side rule suggestions** (high-ER topics uncovered in the last 60 days matching active account profiles), call `suggest_topics` (also writes to `inbox` without auto-scheduling).
- For **competitor bookmarks**, use `list_bookmarks` / `add_bookmark` (store short **excerpts** `≤ 2000` chars with source attribution — never full reposted articles) and `update_bookmark` to record reusable teardowns (`hook`, `structure`, `takeaway`, which automatically advances `inbox` → `analyzed`).

#### Step 2 — Master Draft & Account/Material Prep
- Inspect existing accounts (`list_accounts`, `get_account`; create or update manual account profiles with `create_account` / `update_account` when asked).
- Create the content from an idea or fresh prompt via `create_content` (specify `content_type` such as `dynamic`, `article`, or `video`, and target platforms), or refine an existing draft via `list_contents` / `get_content` / `update_content`.
- Reuse existing media and text assets first (`list_materials`, `get_material`, `list_hooks`, `list_tagsets`); upload local files or create text materials (`hook`, `tagset`, `template`, `note`) via `upload_material` and maintain tags/license metadata via `update_material`. Note: images with `license = "unknown"` trigger a compliance warning on `high`-risk platforms.

#### Step 3 — Drafting & Validating Platform Variants
Always execute in this exact order (also encapsulated by the `draft-variants` prompt):
1. **Load rules & voice**: Read `banyan://platforms/capabilities` (or call `get_platform_capabilities`) and `banyan://accounts/{id}/profile` (or call `get_account`) for each target account.
2. **Load current version**: Call `get_content` (or read `banyan://contents/{id}`) to obtain each variant's current `version` (use `expected_version: 0` only when adding a brand-new platform variant).
3. **Adapt cleanly per platform**:
   - Store `tags` as raw tag words **without `#`**, with no spaces or `#` inside individual tags (Banyan formats them according to `tag_syntax`: `hash` → `#a #b`, `hash_wrapped` → `#a# #b#`, `list` → separate platform field). Note that for `hash` and `hash_wrapped`, rendered tags count toward the body character limit.
   - Respect platform `extra` fields (e.g., for X threads, put the first tweet in `body` and **only follow-up replies** in `extra.thread: ["reply 2", "reply 3"]` — never repeat `body` in `extra.thread[0]` — with every item passing X weighted counting `≤ 280`; Bilibili partition/collection; Zhihu question URL).
   - Attach media matching `media_kinds`, `media_min`..`media_max`, `cover` (`required` vs `optional`), and `media_ratio_hint` / `cover_ratio_hint` (10% tolerance).
4. **Write with lock**: Call `write_variant` with `expected_version`.
5. **Validate immediately**: Call `validate_variant` right after `write_variant`.
   - If any `level = "block"` issue exists, revise and repeat `write_variant` (with the new incremented `version`) → `validate_variant` until `ok = true`.
   - Report any `warn` / `info` issues (such as ratio deviation, tag count, recommended length, or sensitive/commercial wordlist hits) clearly to the user.
6. **Hand off for human approval**: Tell the user the variants are drafted and validated (`valid`), remind them that agent-modified variants require human review, and ask them to inspect and click **Approve** in the Banyan editor UI.

#### Step 4 — Publish Preparation & Job Management
- Only call `prepare_publish` after the user confirms variants are `approved` (calling it earlier returns `VALIDATION_FAILED` or `AGENT_EDITS_UNREVIEWED`).
- Optionally inspect `check_channel_health` (reads the last recorded channel health; does **not** trigger a live check, which is admin-only REST `POST /channels/{id}/check`) and verify target accounts are `active`.
- Monitor progress gently with `get_publish_job` or `list_publish_jobs` (respect rate limits — do not tight-poll):
  - `api` / `mcp` channels advance to `ready` (waiting for confirmation).
  - `manual` and `extension` channels advance to `awaiting_manual` (never `ready`; the human finishes posting on the platform page and, if needed, records the post URL in the UI).
- Lifecycle adjustments (`write` scope):
  - `cancel_publish`: cancels targets in `pending`, `validating`, `filling`, `ready`, or `awaiting_manual` (cannot cancel `submitting` or `unknown`).
  - `retry_publish`: retries `failed` targets (max 3 retries; resets to `pending`, cancels any stale handle, re-prefills, and still requires fresh confirmation).
  - `reschedule_publish`: updates `scheduled_at` **only** on targets still in `pending` state; calling this with an API token automatically clears any human-granted `auto_submit` flag.

#### Step 5 — Publishing Confirmation Matrix (`docs/08 §4`)
Every gate is enforced in `services/` by **actor type** (human session vs API token), identically across MCP and REST:

| Platform Risk Level | Token Configuration | `prepare_publish` | `confirm_publish` |
| --- | --- | --- | --- |
| Any | No `publish` scope, OR `allow_agent_submit = false` (default), OR `confirmed ≠ true` | Stops at `ready` (or `awaiting_manual`) | **Rejected**: `CONFIRM_REQUIRED` |
| `low` (e.g. `x`, `zhihu`) | `publish` + `allow_agent_submit = true` + `confirmed = true` | Stops at `ready` | **Allowed** (`confirmed_via = mcp`) |
| `medium` (e.g. `bilibili`) | `publish` + `allow_agent_submit = true` + `confirmed = true` | Stops at `ready` | **Allowed** (audit tagged `agent_direct`, visible on overview) |
| `high` (e.g. `xiaohongshu`) | Any token | Stops at `awaiting_manual` / `ready` (`manual` / `extension` channels only) | **ALWAYS rejected**: `HIGH_RISK_REQUIRES_UI` |

> `confirmed = true` is a safeguard against accidental tool sequencing, **not** an authorization bypass. Only a human UI session can create tokens or enable `allow_agent_submit`.

#### Step 6 — Analytics & Honest Manual Backfill
- Inspect single-content cross-platform results with `get_content_performance`, account growth with `get_account_analytics`, 5-dimension history (content, platform, topic/tag, format including `x_thread`, time) with `get_history_analytics`, and Top/Bottom rankings with `get_top_contents`.
- **Analytics discipline**:
  - Default ranking window is `d7` (7–8 days post-publish); also `d1` (24–36h), `d30` (30–33d), and `custom` (outside tolerance).
  - Compare platforms using **ratios** (`ER = (likes + comments + shares + saves) / views`, `like_rate`, `comment_rate`, `save_rate`) and **medians / boxplots** — **never sum raw views across platforms**.
  - Best-posting-time heatmaps require `≥ 20` valid ER samples (`sufficient_sample = true`); never claim best time slots below that threshold.
  - Series trends require `≥ 3` published contents per topic; anomalies are `> 3×` (`high`) or `< 0.3×` (`low`) vs 90-day account median ER (`≥ 3` baseline posts).
- **Manual backfill** (`record_account_snapshot`, `record_post_metrics`):
  - Only record values explicitly provided by the user (e.g., read from screenshots or platform dashboards).
  - Never invent missing numbers and never pass `0` for unknown fields — leave missing metrics unset (`null`).
  - Explicitly note to the user that the snapshot is saved with `source = "manual"`.

#### Step 7 — Weekly Review
- Read `banyan://reports/latest` (or use `list_reports` / `get_report`, or trigger/refresh a weekly report via `generate_report`) together with `get_top_contents` and `get_history_analytics` (or invoke the `weekly-review` prompt).
- Summarize top/bottom performers, platform & format differences, anomalies, missing-metric follow-ups, and next-week schedule; then write data-backed next-cycle topic proposals into `inbox` via `add_idea` (never auto-scheduled).

---

## Complete MCP Inventory (`docs/08 §3.2–§3.4`)

### Tools (42)

| Group | Tool | Scope | Mutates State | Purpose |
| --- | --- | --- | --- | --- |
| Platforms | `get_platform_capabilities` | `read` | No | Platform capability registry (limits, media, tag syntax, risk level) — **read before drafting** |
| Accounts | `list_accounts` | `read` | No | List accounts, statuses, and profiles |
| Accounts | `get_account` | `read` | No | Account profile, status, and health details |
| Accounts | `create_account` | `write` | Yes | Create a manual account |
| Accounts | `update_account` | `write` | Yes | Update account profile (`positioning`, `cadence`, `notes`, etc.) |
| Accounts | `get_account_analytics` | `read` | No | Account growth curves and cross-platform comparison |
| Accounts | `record_account_snapshot` | `write` | Yes | Manual backfill of an account snapshot (`source = "manual"`) |
| Contents | `list_contents` | `read` | No | List master drafts with filters |
| Contents | `get_content` | `read` | No | Read master draft and all platform variants (including each variant's `version`) |
| Contents | `create_content` | `write` | Yes | Create a content draft (from scratch or an idea) |
| Contents | `update_content` | `write` | Yes | Edit master draft fields (`title`, `summary`, `body_md`, `topics`, etc.) |
| Contents | `write_variant` | `write` | Yes | Write platform variant with optimistic lock (`expected_version`) and auto-validate |
| Contents | `validate_variant` | `read` | No | Run platform validation rules without mutating state |
| Publishing | `prepare_publish` | `write` | Yes | Create publish job and prefill approved variants (stops at `ready` / `awaiting_manual`) |
| Publishing | `confirm_publish` | **`publish`** | Yes | Submit a `ready` target (blocked by default; requires `allow_agent_submit`, `confirmed = true`, `low`/`medium` risk) |
| Publishing | `cancel_publish` | `write` | Yes | Cancel pre-submission publish target(s) |
| Publishing | `retry_publish` | `write` | Yes | Retry `failed` target (max 3 retries; re-prefills, still requires confirmation) |
| Publishing | `reschedule_publish` | `write` | Yes | Change `scheduled_at` on `pending` target(s) (clears `auto_submit` for tokens) |
| Publishing | `list_publish_jobs` | `read` | No | List publish jobs and per-state counts |
| Publishing | `get_publish_job` | `read` | No | Inspect publish job, targets, `filled_url`, and error details |
| Analytics | `get_content_performance` | `read` | No | Cross-platform performance ratios for one content (`d1`/`d7`/`d30`/`latest`) |
| Analytics | `get_history_analytics` | `read` | No | 5-dimension historical analytics (content, platform, topic/tag, format, time) |
| Analytics | `get_top_contents` | `read` | No | Top / Bottom N posts ranked by ratio or metric |
| Analytics | `record_post_metrics` | `write` | Yes | Manual backfill of post metrics (`source = "manual"`) |
| Analytics | `get_topic_context` | `read` | No | Read-only ideation bundle (account profiles, Top/Bottom, ideas, bookmarks) |
| Analytics | `suggest_topics` | `write` | Yes | Run server-side rule-based topic suggestions into `inbox` |
| Analytics | `list_reports` | `read` | No | List generated weekly reports |
| Analytics | `get_report` | `read` | No | Read a specific weekly report (Markdown + structured sections) |
| Analytics | `generate_report` | `write` | Yes | Generate/refresh the weekly report immediately |
| Materials | `list_materials` | `read` | No | Search/filter media & text materials (kind, tag, ratio, license, query) |
| Materials | `get_material` | `read` | No | Material metadata and usage history |
| Materials | `list_tagsets` | `read` | No | List reusable platform/topic tag sets |
| Materials | `list_hooks` | `read` | No | List reusable title/opening hook snippets |
| Materials | `upload_material` | `write` | Yes | Upload a local file or create a text material (`hook`/`tagset`/`template`/`note`) |
| Materials | `update_material` | `write` | Yes | Update material title, tags, or license metadata |
| Ideas / Bookmarks | `list_ideas` | `read` | No | List ideas in the pool (filter by status, topic, query) |
| Ideas / Bookmarks | `add_idea` | `write` | Yes | Add a candidate idea (defaults to `inbox`) |
| Ideas / Bookmarks | `update_idea` | `write` | Yes | Update idea fields or status |
| Ideas / Bookmarks | `list_bookmarks` | `read` | No | List competitor bookmarks |
| Ideas / Bookmarks | `add_bookmark` | `write` | Yes | Save a competitor bookmark (excerpt `≤ 2000` chars + attribution) |
| Ideas / Bookmarks | `update_bookmark` | `write` | Yes | Add teardown fields (`hook`, `structure`, `takeaway`) — auto-advances to `analyzed` |
| System | `check_channel_health` | `read` | No | Read the latest recorded channel health check (does not trigger a live probe) |

### Resources (5)

| URI | Contents |
| --- | --- |
| `banyan://platforms/capabilities` | Platform capability registry (limits, counters, media rules, tag syntax, risk levels) |
| `banyan://accounts/{id}/profile` | Account profile: positioning, persona/audience, cadence, notes |
| `banyan://contents/{id}` | Master draft and all platform variants (with `version` and status) |
| `banyan://ideas/inbox` | Ideas currently in `inbox` awaiting human triage |
| `banyan://reports/latest` | Latest weekly report in Markdown |

### Prompts (2)

- `draft-variants` — Given `content_id`, read `banyan://platforms/capabilities` first, then draft and validate a variant for each requested platform.
- `weekly-review` — Read `banyan://reports/latest` plus Top/Bottom performers and synthesize actionable weekly review takeaways.

### Intentionally Excluded from MCP (UI / Admin Only)

Never search for or invent MCP tools for these — instruct the user to perform them in the Banyan UI:
- **Human-session-only (`HUMAN_ONLY`)**: approving/unapproving variants (`approve`/`unapprove`), creating/editing `stdio` MCP channels, pairing the browser extension, creating API tokens or enabling `allow_agent_submit`, enabling `auto_submit` on scheduled publish jobs/targets, resolving `unknown` publish targets (`resolve`), and marking `manual` targets as published (`manual-done`).
- **Admin settings**: users, API tokens, channel management, live channel probes (`POST /channels/{id}/check`), webhooks, audit log inspection, and sensitive/commercial wordlists.
- **Interactive CSV import**: 3-step CSV upload/mapping/preview/commit/rollback (use `record_account_snapshot` / `record_post_metrics` for agent backfills instead).

---

## Error-Code Recovery Table (`docs/08 §3.5`)

Every Banyan MCP error carries a stable `code`. Handle each code deterministically:

| Error `code` | Meaning | Required Agent Recovery Action |
| --- | --- | --- |
| `VALIDATION_FAILED` | Variant failed platform validation (`details` lists issues), or `prepare_publish` found a variant not in `approved` status | Inspect `details`, fix all `block` issues via `write_variant` + `validate_variant` until `ok = true`. If already `valid` but not `approved`, stop and ask the user to approve it in the Banyan UI before retrying `prepare_publish`. |
| `CONFIRM_REQUIRED` | Token lacks `publish` scope, `allow_agent_submit` is `false` (default), or `confirmed = true` was omitted | **STOP immediately.** Do not attempt workarounds. Tell the user to open Banyan's Publish Center and confirm submission in the UI (note: enabling `allow_agent_submit` for future `low`/`medium` posts can only be done by a human in **Settings → API Tokens**). |
| `HIGH_RISK_REQUIRES_UI` | Target platform is `high` risk (e.g. `xiaohongshu`), which can never be submitted by any token (MCP or REST) | **STOP immediately.** Tell the user clearly that this high-risk platform requires manual submission/confirmation in the Banyan UI (via `manual` or `extension` channel). |
| `HUMAN_ONLY` | Action accepts only a human UI session (approving variants, stdio MCP channel setup, extension pairing, token management / `allow_agent_submit`, `auto_submit`, resolving `unknown` targets, `manual-done`) | **STOP immediately.** Explain the exact step the user needs to perform in the Banyan UI and wait for them to finish. |
| `STALE_PAYLOAD` | Variant changed after `fill()` froze `payload_sha256`; prefill and confirmation are invalidated and target returned to `pending` | **STOP confirming.** Inform the user that the modified variant is back in `draft` and must be re-reviewed and approved in the Banyan UI so Banyan can re-prefill before a fresh confirmation. |
| `VERSION_CONFLICT` | `expected_version` passed to `write_variant` is stale (human or another caller edited concurrently) | **NEVER overwrite blindly.** Call `get_content` (or read `banyan://contents/{id}`), inspect the latest content and `version`, merge while preserving human edits, and retry `write_variant` with the fresh `expected_version` followed by `validate_variant`. |
| `AGENT_EDITS_UNREVIEWED` | Variant has unreviewed agent edits (`agent_modified_at` is set) and cannot enter publishing | **STOP before publishing.** Tell the user to open the content editor in Banyan's UI, review your edits, and click **Approve** before running `prepare_publish`. |
| `CHANNEL_DOWN` | Publishing or collection channel is offline or unhealthy (e.g. extension offline > 2 min, expired session, unreachable MCP/API) | Call `check_channel_health` to report the last known status, inform the user, and suggest either using the fallback `manual` channel or repairing/re-checking the channel in the Banyan UI (`POST /channels/{id}/check` is admin-only). |
| `RATE_LIMITED` | Token exceeded rate limits (`60 req/min`, `20 write/min`, or `50 confirm/day` default cap) | Back off cleanly before retrying; reduce polling frequency and batch reads. If the daily `confirm_publish` cap is reached, wait for reset or ask the user to confirm directly in the Banyan UI. |

---

## Scopes, Rate Limits & Audit Awareness

| Control | Limit / Rule |
| --- | --- |
| `read` scope | All read-only tools and all 5 `banyan://` resources |
| `write` scope | Content, variant, material, account, idea, bookmark, manual metric backfill, report/suggestion generation, `prepare_publish`, `cancel_publish`, `retry_publish`, `reschedule_publish` |
| `publish` scope | Eligible for `confirm_publish` (still gated by `allow_agent_submit = true`, `confirmed = true`, and `low`/`medium` platform risk) |
| `admin` scope | REST-only admin endpoints — **not exposed in MCP** |
| Total call rate | `≤ 60 requests / min` per token (`RATE_LIMITED`) |
| Write call rate | `≤ 20 write requests / min` per token (`RATE_LIMITED`) |
| `confirm_publish` cap | Configurable daily limit per token, default `≤ 50 / day` (`RATE_LIMITED`) |
| External MCP channels | `≤ 2` concurrent calls per channel, `120s` default timeout |
| Audit & retention | Every MCP call logged in `agent_runs` (90 days, sanitized); every state change logged in `audit_logs` (`actor_type = agent`, permanent) |

---

## Quick Example Walkthrough

> **User:** "Use Banyan to turn our 'Fit once, apply everywhere' idea into drafts for 小红书, X, B站, and 知乎, and leave them ready for me to review."

1. Call `list_ideas` to locate the idea (and `list_accounts` to see which accounts & platforms are active).
2. Call `create_content` to create the master draft from that idea (`body_md`, `topics`, `content_type`, `platforms: ["xiaohongshu", "x", "bilibili", "zhihu"]`).
3. Read `banyan://platforms/capabilities` (or call `get_platform_capabilities`) and `banyan://accounts/{id}/profile` (or `get_account`) for each account; check reusable assets with `list_materials` / `list_tagsets` / `list_hooks`.
4. Call `get_content` to confirm each variant's `version`.
5. For each of `xiaohongshu`, `x`, `bilibili`, `zhihu`:
   - Call `write_variant` with `expected_version` (adapting title, body, raw `tags`, `extra.thread` follow-up replies for X if needed, and valid `media`).
   - Immediately call `validate_variant`; fix any `block` issues and re-validate until `ok = true`.
6. **Stop and hand off**: Summarize the 4 validated variants, highlight any `warn`/`info` notices (such as cover ratio or `license = unknown` on `xiaohongshu`), and ask the user to review and click **Approve** in the Banyan editor UI before calling `prepare_publish`.
