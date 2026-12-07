"""Weekly analytics reports: generation, Markdown export, upsert, and Monday auto-schedule
(docs/03 §4.E, docs/06 §6, docs/09 §2 & §6).

Synchronous, portable SQL only. Missing metrics stay ``None`` (rendered as ``—`` in Markdown,
never 0), upserts go through ``banyan.db.ops.upsert()``, and Monday scheduling runs a read-only
pre-check first so idle SQLite instances take ZERO write locks.
"""

import statistics
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..db import ops
from ..db.base import Database
from ..errors import ApiError
from ..ids import new_id
from ..models import (
    Account,
    AccountSnapshot,
    Content,
    ContentVariant,
    Idea,
    Job,
    PublishJob,
    PublishTarget,
    Report,
    User,
)
from ..platforms.registry import get_platform
from . import account_analytics, analytics, history_analytics, webhooks
from .analytics import Post
from .scope import get_owned, owned

WEEKDAY_NAMES_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
OBSERVATION_LIST_LIMIT = 20
PLAN_LIST_LIMIT = 50


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _platform_label(code: str) -> str:
    cap = get_platform(code)
    return cap.name_zh if cap is not None else code


def last_completed_week_start(now: datetime, timezone: str) -> date:
    """Return the Monday date of the last completed Mon-Sun week in ``timezone``."""
    local_today = now.astimezone(ZoneInfo(timezone)).date()
    current_monday = local_today - timedelta(days=local_today.weekday())
    return current_monday - timedelta(days=7)


def resolve_period(period_start: date | None, *, now: datetime, timezone: str) -> tuple[date, date]:
    """Validate or default the report week ``(period_start, period_end)`` (Monday..Sunday)."""
    local_today = now.astimezone(ZoneInfo(timezone)).date()
    current_monday = local_today - timedelta(days=local_today.weekday())
    if period_start is None:
        start = current_monday - timedelta(days=7)
    else:
        if period_start.weekday() != 0:
            raise ApiError(
                422,
                "INVALID_PERIOD_START",
                "period_start must be a Monday (YYYY-MM-DD)",
                {"period_start": period_start.isoformat()},
            )
        if period_start > current_monday:
            raise ApiError(
                422,
                "PERIOD_IN_FUTURE",
                "period_start cannot be in a future week",
                {"period_start": period_start.isoformat()},
            )
        start = period_start
    return start, start + timedelta(days=6)


def extract_summary(report: Report) -> dict[str, Any]:
    raw = report.data if isinstance(report.data, dict) else {}
    summary = raw.get("summary")
    if isinstance(summary, dict):
        return {
            "published_count": int(summary.get("published_count", 0)),
            "platforms_count": int(summary.get("platforms_count", 0)),
            "anomalies_count": int(summary.get("anomalies_count", 0)),
            "metrics_due_count": int(summary.get("metrics_due_count", 0)),
            "metrics_missed_count": int(summary.get("metrics_missed_count", 0)),
            "account_alerts_count": int(summary.get("account_alerts_count", 0)),
            "scheduled_ideas_count": int(summary.get("scheduled_ideas_count", 0)),
            "scheduled_targets_count": int(summary.get("scheduled_targets_count", 0)),
            "best_content_title": summary.get("best_content_title"),
            "best_platform": summary.get("best_platform"),
            "best_er": summary.get("best_er"),
        }
    return {
        "published_count": 0,
        "platforms_count": 0,
        "anomalies_count": 0,
        "metrics_due_count": 0,
        "metrics_missed_count": 0,
        "account_alerts_count": 0,
        "scheduled_ideas_count": 0,
        "scheduled_targets_count": 0,
        "best_content_title": None,
        "best_platform": None,
        "best_er": None,
    }


def list_reports(
    session: Session,
    actor: Actor,
    *,
    since: date | None = None,
    until: date | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Report], int]:
    if since is not None and until is not None and since > until:
        raise ApiError(422, "INVALID_RANGE", "since must not be after until")
    query = owned(select(Report), Report.owner_id, actor)
    if since is not None:
        query = query.where(Report.period_start >= since)
    if until is not None:
        query = query.where(Report.period_start <= until)
    total = int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = list(
        session.scalars(
            query.order_by(Report.period_start.desc(), Report.created_at.desc(), Report.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return rows, total


def get_report(session: Session, actor: Actor, report_id: uuid.UUID) -> Report:
    return get_owned(session, Report, report_id, Report.owner_id, actor, what="Report")


# --- Report building blocks (docs/06 §6) ---------------------------------------------------------


def _serialize_metrics(
    snapshot: Any,
    derived: Any,
) -> dict[str, Any] | None:
    if snapshot is None or derived is None:
        return None
    return {
        "window_kind": snapshot.window_kind,
        "captured_at": _aware(snapshot.captured_at).isoformat(),
        "source": snapshot.source,
        "views": derived.views,
        "likes": derived.likes,
        "comments": derived.comments,
        "shares": derived.shares,
        "saves": derived.saves,
        "er": round(derived.er, 6) if derived.er is not None else None,
        "like_rate": round(derived.like_rate, 6) if derived.like_rate is not None else None,
        "comment_rate": round(derived.comment_rate, 6) if derived.comment_rate is not None else None,
        "save_rate": round(derived.save_rate, 6) if derived.save_rate is not None else None,
        "partial": derived.partial,
    }


def _platform_follower_gains(
    session: Session,
    accounts_list: Sequence[Account],
    *,
    period_start: date,
    period_end: date,
) -> dict[str, dict[str, Any]]:
    """Compute per-platform weekly follower start, end, and net gain from ``account_snapshots``."""
    by_platform_accounts: dict[str, list[Account]] = defaultdict(list)
    for acc in accounts_list:
        by_platform_accounts[acc.platform_code].append(acc)

    account_ids = [acc.id for acc in accounts_list]
    snaps_by_account: dict[uuid.UUID, list[AccountSnapshot]] = {aid: [] for aid in account_ids}
    if account_ids:
        rows = session.scalars(
            select(AccountSnapshot)
            .where(
                AccountSnapshot.account_id.in_(account_ids),
                AccountSnapshot.captured_on <= period_end,
            )
            .order_by(AccountSnapshot.captured_on, AccountSnapshot.created_at, AccountSnapshot.id)
        ).all()
        for snap in rows:
            snaps_by_account[snap.account_id].append(snap)

    out: dict[str, dict[str, Any]] = {}
    for platform_code, accs in by_platform_accounts.items():
        starts: list[int] = []
        ends: list[int] = []
        gains: list[int] = []
        incomplete = False

        for acc in accs:
            resolved = account_analytics.resolve_daily_snapshots(snaps_by_account[acc.id])
            with_followers = [s for s in resolved if s.followers is not None]
            in_week = [s for s in with_followers if period_start <= s.captured_on <= period_end]
            end_snap = in_week[-1] if in_week else None
            if end_snap is None:
                incomplete = True
                continue
            prior_snaps = [
                s
                for s in with_followers
                if s.captured_on <= period_start and s.captured_on < end_snap.captured_on
            ]
            start_snap = prior_snaps[-1] if prior_snaps else None
            if start_snap is None:
                incomplete = True
                continue
            assert start_snap.followers is not None and end_snap.followers is not None
            starts.append(start_snap.followers)
            ends.append(end_snap.followers)
            gains.append(end_snap.followers - start_snap.followers)

        out[platform_code] = {
            "followers_start": sum(starts) if starts else None,
            "followers_end": sum(ends) if ends else None,
            "follower_net_gain": sum(gains) if gains else None,
            "followers_incomplete": incomplete,
        }
    return out


def _highlight_reasons(
    post: Post,
    er: float,
    *,
    is_best: bool,
    overall_median_er: float | None,
    topic_medians: dict[str, float],
    platform_medians: dict[str, float],
    slot_medians: dict[tuple[int, int], float],
    total_er_samples: int,
    tz: ZoneInfo,
) -> list[str]:
    """Rule-based possible reasons (topic / platform / time slot, docs/06 §6)."""
    reasons: list[str] = []
    content = post.target.variant.content
    platform_code = post.target.variant.platform_code
    platform_name = _platform_label(platform_code)

    # 1. Topic signal
    topic_hits: list[tuple[float, str]] = []
    for raw_topic in content.topics:
        label = raw_topic.strip()
        if not label:
            continue
        med = topic_medians.get(label.lower())
        if med is not None:
            topic_hits.append((med, label))
    if topic_hits and overall_median_er is not None and overall_median_er > 0:
        topic_hits.sort(key=lambda pair: pair[0], reverse=is_best)
        t_med, t_label = topic_hits[0]
        if is_best and t_med >= overall_median_er:
            reasons.append(
                f"话题「{t_label}」近 90 天中位 ER 为 {t_med:.2%}，高于整体中位数 {overall_median_er:.2%}"
            )
        elif not is_best and t_med < overall_median_er:
            reasons.append(
                f"话题「{t_label}」近 90 天中位 ER 为 {t_med:.2%}，低于整体中位数 {overall_median_er:.2%}"
            )

    # 2. Platform signal
    p_med = platform_medians.get(platform_code)
    if p_med is not None and p_med > 0:
        if is_best and er > p_med:
            reasons.append(f"在{platform_name}的表现（{er:.2%}）高于该平台近 90 天中位数（{p_med:.2%}）")
        elif not is_best and er < p_med:
            reasons.append(f"在{platform_name}的表现（{er:.2%}）低于该平台近 90 天中位数（{p_med:.2%}）")

    # 3. Time-slot signal (strictly respects < 20 sample guard from docs/06 §4.5!)
    local_dt = post.published_at.astimezone(tz)
    slot_key = (local_dt.weekday(), local_dt.hour)
    slot_label = f"{WEEKDAY_NAMES_ZH[slot_key[0]]} {slot_key[1]:02d}:00"
    if total_er_samples >= history_analytics.MIN_HEATMAP_SAMPLE and overall_median_er is not None:
        s_med = slot_medians.get(slot_key)
        if s_med is not None:
            if is_best and s_med >= overall_median_er:
                reasons.append(f"发布时段（{slot_label}）历史中位 ER 为 {s_med:.2%}，属于高互动时段")
            elif not is_best and s_med < overall_median_er:
                reasons.append(f"发布时段（{slot_label}）历史中位 ER 为 {s_med:.2%}，偏离高互动时段")
    else:
        reasons.append(f"发布时段为 {slot_label}（历史有效样本不足 20 篇，暂不作时段归因）")

    if not reasons:
        reasons.append(f"发布于{platform_name}（{slot_label}），当前互动率 {er:.2%}")
    return reasons


def _md_cell(text: str) -> str:
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()


def _fmt_int(value: int | None) -> str:
    return "—" if value is None else f"{value:,}"


def _fmt_signed_int(value: int | None) -> str:
    if value is None:
        return "—"
    return f"+{value:,}" if value > 0 else f"{value:,}"


def _fmt_er(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.2f}%"


def _safe_md_link(url: str | None) -> str:
    if not url:
        return "—"
    cleaned = url.replace("\r", "").replace("\n", "").strip()
    if not cleaned.startswith(("http://", "https://")):
        return _md_cell(cleaned)
    safe = cleaned.replace("|", "%7C").replace(")", "%29").replace(" ", "%20")
    return f"[查看]({safe})"


def render_markdown(period_start: date, period_end: date, data: dict[str, Any]) -> str:
    """Render clean UTF-8 Markdown with all 5 blocks from docs/06 §6."""
    lines: list[str] = [
        f"# 周报（{period_start.isoformat()} ~ {period_end.isoformat()}）",
        "",
        f"> 时区：`{data['timezone']}` · 本周发布 **{data['summary']['published_count']}** 条",
        "",
        "## 1. 本周发布",
        "",
    ]

    published: list[dict[str, Any]] = data["published"]
    if not published:
        lines.append("本周暂无已发布记录。")
    else:
        lines.append("| 内容 | 平台 | 账号 | 链接 | 曝光 / 阅读 | 互动 | 互动率 ER |")
        lines.append("| --- | --- | --- | --- | ---: | ---: | ---: |")
        for item in published:
            m = item.get("metrics") or {}
            views = m.get("views")
            eng = item.get("engagement")
            er = m.get("er")
            lines.append(
                f"| {_md_cell(item['content_title'])} | {_platform_label(item['platform_code'])} "
                f"| {_md_cell(item['account_name'])} | {_safe_md_link(item.get('post_url'))} "
                f"| {_fmt_int(views)} | {_fmt_int(eng)} | {_fmt_er(er)} |"
            )

    lines.extend(["", "## 2. 各平台数据", ""])
    platforms: list[dict[str, Any]] = data["platforms"]
    if not platforms:
        lines.append("暂无平台数据。")
    else:
        lines.append("| 平台 | 发布数 | 总互动 | 中位 ER | 粉丝净增 |")
        lines.append("| --- | ---: | ---: | ---: | ---: |")
        for row in platforms:
            lines.append(
                f"| {_platform_label(row['platform_code'])} | {row['posts']} "
                f"| {_fmt_int(row['total_engagement'])} | {_fmt_er(row['median_er'])} "
                f"| {_fmt_signed_int(row['follower_net_gain'])} |"
            )

    lines.extend(["", "## 3. 表现最好 / 最差", ""])
    highlights = data["highlights"]
    best = highlights.get("best")
    worst = highlights.get("worst")
    if best is None and worst is None:
        lines.append("本周尚无含互动率（ER）数据的已发布内容，无法评选表现最好 / 最差。")
    else:
        if best is not None:
            best_plat = _platform_label(best["platform_code"])
            lines.append(
                f"- **表现最好**：{_md_cell(best['content_title'])}（{best_plat}，"
                f"ER **{_fmt_er(best['er'])}**，曝光 {_fmt_int(best['views'])}，"
                f"点赞 {_fmt_int(best['likes'])}）"
            )
            for reason in best.get("reasons", []):
                lines.append(f"  - 可能原因：{reason}")
        if worst is not None:
            worst_plat = _platform_label(worst["platform_code"])
            lines.append(
                f"- **表现最差**：{_md_cell(worst['content_title'])}（{worst_plat}，"
                f"ER **{_fmt_er(worst['er'])}**，曝光 {_fmt_int(worst['views'])}，"
                f"点赞 {_fmt_int(worst['likes'])}）"
            )
            for reason in worst.get("reasons", []):
                lines.append(f"  - 可能原因：{reason}")

    lines.extend(["", "## 4. 观察", ""])
    obs = data["observations"]
    lines.append(
        f"- **待采集**：窗口正开着待回填 **{obs['metrics_due_count']}** 项，"
        f"近 14 天错过窗口 **{obs['metrics_missed_count']}** 项。"
    )
    anomalies: list[dict[str, Any]] = obs.get("er_anomalies", [])
    if anomalies:
        lines.append(f"- **互动率异常（3× / 0.3×）**：共 {len(anomalies)} 条")
        for anomaly in anomalies:
            tag = "异常高" if anomaly["kind"] == "high" else "异常低"
            a_plat = _platform_label(anomaly["platform_code"])
            lines.append(
                f"  - [{tag}] {_md_cell(anomaly['content_title'])}（{a_plat}）："
                f"ER {_fmt_er(anomaly['er'])}（账号近 90 天中位数 {_fmt_er(anomaly['baseline_median_er'])}，"
                f"{anomaly['ratio']:.2f}×）"
            )
    else:
        lines.append("- **互动率异常（3× / 0.3×）**：本周无异常波动。")

    alerts: list[dict[str, Any]] = obs.get("account_alerts", [])
    if alerts:
        lines.append(f"- **账号提醒**：共 {len(alerts)} 条")
        for alert in alerts:
            lines.append(
                f"  - {_md_cell(alert['display_name'])}（{_platform_label(alert['platform_code'])}）："
                f"{alert['message']}"
            )
    else:
        lines.append("- **账号提醒**：所有账号状态正常。")

    lines.extend(["", "## 5. 下周计划", ""])
    plan = data["next_week_plan"]
    ideas_list: list[dict[str, Any]] = plan.get("scheduled_ideas", [])
    targets_list: list[dict[str, Any]] = plan.get("scheduled_targets", [])
    if not ideas_list and not targets_list:
        lines.append(f"下周（{plan['period_start']} ~ {plan['period_end']}）暂无已排期选题或定时发布目标。")
    else:
        if ideas_list:
            lines.append("### 已排期选题")
            for idea in ideas_list:
                when_str = idea["scheduled_for"] or "未定日期"
                cleaned_topics = [_md_cell(t) for t in idea["topics"]]
                topics_str = f" [{', '.join(cleaned_topics)}]" if cleaned_topics else ""
                lines.append(f"- `{when_str}` {_md_cell(idea['title'])}{topics_str}")
            lines.append("")
        if targets_list:
            lines.append("### 下周定时发布")
            for target in targets_list:
                t_plat = _platform_label(target["platform_code"])
                t_acc = _md_cell(target["account_name"])
                lines.append(
                    f"- `{target['scheduled_at']}` {_md_cell(target['content_title'])} "
                    f"→ {t_plat}（{t_acc}，状态 `{target['state']}`）"
                )

    return "\n".join(lines).rstrip() + "\n"


def build_report_payload(
    session: Session,
    actor: Actor,
    *,
    period_start: date,
    period_end: date,
    timezone: str,
    now: datetime,
) -> dict[str, Any]:
    """Assemble the complete 5-block weekly report JSON payload (docs/06 §6)."""
    tz = ZoneInfo(timezone)
    next_monday = period_start + timedelta(days=7)
    start_utc = datetime(
        period_start.year, period_start.month, period_start.day, 0, 0, 0, tzinfo=tz
    ).astimezone(UTC)
    end_utc = datetime(next_monday.year, next_monday.month, next_monday.day, 0, 0, 0, tzinfo=tz).astimezone(
        UTC
    )
    inclusive_end_utc = end_utc - timedelta(microseconds=1)

    # 1. Published posts in [period_start, period_end]
    week_posts = history_analytics.load_published_posts(
        session,
        actor,
        start_utc=start_utc,
        end_utc=inclusive_end_utc,
    )
    week_resolved = {p.target.id: p.metrics("latest") for p in week_posts}

    published_items: list[dict[str, Any]] = []
    for post in sorted(week_posts, key=lambda p: (p.published_at, str(p.target.id)), reverse=True):
        snap, derived = week_resolved[post.target.id]
        content = post.target.variant.content
        published_items.append(
            {
                "target_id": str(post.target.id),
                "job_id": str(post.target.job_id),
                "content_id": str(content.id),
                "content_title": content.title,
                "content_type": content.content_type,
                "format_code": history_analytics.classify_format(post.target),
                "topics": list(content.topics),
                "platform_code": post.target.variant.platform_code,
                "account_id": str(post.target.account_id),
                "account_name": post.target.account.display_name,
                "post_url": post.target.post_url,
                "published_at": post.published_at.isoformat(),
                "engagement": history_analytics.post_engagement(derived),
                "metrics": _serialize_metrics(snap, derived),
            }
        )

    # 2. Per-platform metrics + follower net gain from account_snapshots
    user_accounts = list(
        session.scalars(
            owned(select(Account).where(Account.deleted_at.is_(None)), Account.owner_id, actor).order_by(
                Account.platform_code, Account.created_at, Account.id
            )
        )
    )
    follower_map = _platform_follower_gains(
        session, user_accounts, period_start=period_start, period_end=period_end
    )

    posts_by_platform: dict[str, list[Post]] = defaultdict(list)
    for post in week_posts:
        posts_by_platform[post.target.variant.platform_code].append(post)

    platform_codes = sorted(set(posts_by_platform) | set(follower_map))
    platform_rows: list[dict[str, Any]] = []
    for code in platform_codes:
        group = posts_by_platform.get(code, [])
        ers: list[float] = []
        eng_values: list[int | None] = []
        for post in group:
            _, derived = week_resolved[post.target.id]
            if derived is None:
                continue
            eng_values.append(history_analytics.post_engagement(derived))
            if derived.er is not None:
                ers.append(derived.er)
        fg = follower_map.get(
            code,
            {
                "followers_start": None,
                "followers_end": None,
                "follower_net_gain": None,
                "followers_incomplete": True,
            },
        )
        platform_rows.append(
            {
                "platform_code": code,
                "posts": len(group),
                "posts_with_er": len(ers),
                "total_engagement": history_analytics._sum_optional(eng_values),
                "median_er": round(statistics.median(ers), 6) if ers else None,
                **fg,
            }
        )

    # 3. Best / worst highlights with rule-based reasons (topic / platform / time slot)
    hist_ref_end = min(now, inclusive_end_utc)
    hist_start = hist_ref_end - timedelta(days=history_analytics.ANOMALY_LOOKBACK_DAYS)
    hist_posts = history_analytics.load_published_posts(
        session, actor, start_utc=hist_start, end_utc=hist_ref_end
    )
    hist_ers_all: list[float] = []
    hist_topic_ers: dict[str, list[float]] = defaultdict(list)
    hist_platform_ers: dict[str, list[float]] = defaultdict(list)
    hist_slot_ers: dict[tuple[int, int], list[float]] = defaultdict(list)
    for hpost in hist_posts:
        _, hderived = hpost.metrics("latest")
        if hderived is None or hderived.er is None:
            continue
        hist_ers_all.append(hderived.er)
        hist_platform_ers[hpost.target.variant.platform_code].append(hderived.er)
        local_dt = hpost.published_at.astimezone(tz)
        hist_slot_ers[(local_dt.weekday(), local_dt.hour)].append(hderived.er)
        seen_topics: set[str] = set()
        for raw_topic in hpost.target.variant.content.topics:
            key = raw_topic.strip().lower()
            if key and key not in seen_topics:
                seen_topics.add(key)
                hist_topic_ers[key].append(hderived.er)

    overall_median_er = statistics.median(hist_ers_all) if hist_ers_all else None
    topic_medians = {k: statistics.median(v) for k, v in hist_topic_ers.items()}
    platform_medians = {k: statistics.median(v) for k, v in hist_platform_ers.items()}
    slot_medians = {k: statistics.median(v) for k, v in hist_slot_ers.items()}

    ranked: list[tuple[float, Post, Any]] = []
    for post in week_posts:
        _, derived = week_resolved[post.target.id]
        if derived is not None and derived.er is not None:
            ranked.append((derived.er, post, derived))
    ranked.sort(key=lambda item: (-item[0], item[1].published_at, str(item[1].target.id)))

    def _make_highlight(item: tuple[float, Post, Any], *, is_best: bool) -> dict[str, Any]:
        er_val, post_obj, der = item
        content = post_obj.target.variant.content
        reasons = _highlight_reasons(
            post_obj,
            er_val,
            is_best=is_best,
            overall_median_er=overall_median_er,
            topic_medians=topic_medians,
            platform_medians=platform_medians,
            slot_medians=slot_medians,
            total_er_samples=len(hist_ers_all),
            tz=tz,
        )
        return {
            "target_id": str(post_obj.target.id),
            "content_id": str(content.id),
            "content_title": content.title,
            "platform_code": post_obj.target.variant.platform_code,
            "account_name": post_obj.target.account.display_name,
            "post_url": post_obj.target.post_url,
            "published_at": post_obj.published_at.isoformat(),
            "er": round(er_val, 6),
            "views": der.views,
            "likes": der.likes,
            "comments": der.comments,
            "shares": der.shares,
            "saves": der.saves,
            "reasons": reasons,
        }

    best_highlight = _make_highlight(ranked[0], is_best=True) if ranked else None
    worst_highlight = _make_highlight(ranked[-1], is_best=False) if len(ranked) >= 2 else None

    # 4. Observations: pending collections, 3x/0.3x ER anomalies, account alerts
    obs_ref_time = min(now, end_utc)
    recent_for_collection = history_analytics.load_published_posts(
        session,
        actor,
        start_utc=obs_ref_time - analytics.OVERVIEW_PERIOD,
        end_utc=obs_ref_time,
    )
    due_raw, missed_raw = analytics._collection(recent_for_collection, obs_ref_time)

    def _serialize_due(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "target_id": str(entry["target_id"]),
            "content_id": str(entry["content_id"]),
            "content_title": entry["content_title"],
            "platform_code": entry["platform_code"],
            "account_name": entry["account_name"],
            "window_kind": entry["window_kind"],
            "closes_at": _aware(entry["closes_at"]).isoformat(),
        }

    anomalies_raw = history_analytics.detect_er_anomalies(
        session,
        actor,
        week_posts,
        week_resolved,
        window="latest",
        reference_end=hist_ref_end,
    )
    anomalies_serialized = [
        {
            "target_id": str(a["target_id"]),
            "content_id": str(a["content_id"]),
            "content_title": a["content_title"],
            "platform_code": a["platform_code"],
            "account_id": str(a["account_id"]),
            "account_name": a["account_name"],
            "post_url": a["post_url"],
            "published_at": _aware(a["published_at"]).isoformat(),
            "kind": a["kind"],
            "er": round(a["er"], 6),
            "baseline_median_er": round(a["baseline_median_er"], 6),
            "baseline_sample_size": a["baseline_sample_size"],
            "ratio": round(a["ratio"], 4),
            "window_kind": a["window_kind"],
            "source": a["source"],
        }
        for a in anomalies_raw
    ]

    acc_analytics = account_analytics.accounts_analytics(session, actor, timezone=timezone, until=period_end)
    account_alerts: list[dict[str, Any]] = [
        {
            "account_id": str(alert["account_id"]),
            "platform_code": alert["platform_code"],
            "display_name": alert["display_name"],
            "code": alert["code"],
            "severity": alert["severity"],
            "message": alert["message"],
            "details": alert["details"],
        }
        for alert in acc_analytics["alerts"]
    ]
    for acc in user_accounts:
        if acc.status in ("expiring", "expired"):
            account_alerts.append(
                {
                    "account_id": str(acc.id),
                    "platform_code": acc.platform_code,
                    "display_name": acc.display_name,
                    "code": f"account_{acc.status}",
                    "severity": "critical" if acc.status == "expired" else "warning",
                    "message": f"Account status is {acc.status}",
                    "details": {"status": acc.status},
                }
            )

    # 5. Next week plan: scheduled ideas + scheduled publish targets in next week
    next_week_start = period_end + timedelta(days=1)
    next_week_end = period_end + timedelta(days=7)
    next_start_utc = datetime(
        next_week_start.year, next_week_start.month, next_week_start.day, 0, 0, 0, tzinfo=tz
    ).astimezone(UTC)
    after_next_monday = next_week_start + timedelta(days=7)
    next_end_utc = datetime(
        after_next_monday.year, after_next_monday.month, after_next_monday.day, 0, 0, 0, tzinfo=tz
    ).astimezone(UTC)

    scheduled_ideas_rows = list(
        session.scalars(
            owned(
                select(Idea).where(Idea.status == "scheduled"),
                Idea.owner_id,
                actor,
            )
            .order_by(
                Idea.scheduled_for.is_(None),
                Idea.scheduled_for.asc(),
                Idea.score.is_(None),
                Idea.score.desc(),
                Idea.id.asc(),
            )
            .limit(PLAN_LIST_LIMIT)
        ).all()
    )
    scheduled_ideas = [
        {
            "id": str(idea.id),
            "title": idea.title,
            "topics": list(idea.topics),
            "score": idea.score,
            "scheduled_for": idea.scheduled_for.isoformat() if idea.scheduled_for is not None else None,
        }
        for idea in scheduled_ideas_rows
    ]

    scheduled_targets_rows = list(
        session.scalars(
            owned(
                select(PublishTarget)
                .join(PublishJob, PublishJob.id == PublishTarget.job_id)
                .where(
                    PublishTarget.state.not_in(("success", "cancelled")),
                    PublishTarget.scheduled_at.is_not(None),
                    PublishTarget.scheduled_at >= next_start_utc,
                    PublishTarget.scheduled_at < next_end_utc,
                ),
                PublishJob.created_by,
                actor,
            )
            .options(
                joinedload(PublishTarget.variant).joinedload(ContentVariant.content),
                joinedload(PublishTarget.account),
            )
            .order_by(PublishTarget.scheduled_at.asc(), PublishTarget.id.asc())
            .limit(PLAN_LIST_LIMIT)
        ).unique()
    )
    scheduled_targets = [
        {
            "target_id": str(target.id),
            "job_id": str(target.job_id),
            "content_id": str(target.variant.content_id),
            "content_title": target.variant.content.title,
            "platform_code": target.variant.platform_code,
            "account_id": str(target.account_id),
            "account_name": target.account.display_name,
            "state": target.state,
            "scheduled_at": _aware(target.scheduled_at).isoformat() if target.scheduled_at else None,
        }
        for target in scheduled_targets_rows
    ]

    summary = {
        "published_count": len(published_items),
        "platforms_count": len(platform_rows),
        "anomalies_count": len(anomalies_serialized),
        "metrics_due_count": len(due_raw),
        "metrics_missed_count": len(missed_raw),
        "account_alerts_count": len(account_alerts),
        "scheduled_ideas_count": len(scheduled_ideas),
        "scheduled_targets_count": len(scheduled_targets),
        "best_content_title": best_highlight["content_title"] if best_highlight is not None else None,
        "best_platform": best_highlight["platform_code"] if best_highlight is not None else None,
        "best_er": best_highlight["er"] if best_highlight is not None else None,
    }

    return {
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "timezone": timezone,
        "summary": summary,
        "published": published_items,
        "platforms": platform_rows,
        "highlights": {
            "best": best_highlight,
            "worst": worst_highlight,
        },
        "observations": {
            "metrics_due_count": len(due_raw),
            "metrics_due": [_serialize_due(e) for e in due_raw[:OBSERVATION_LIST_LIMIT]],
            "metrics_missed_count": len(missed_raw),
            "metrics_missed": [_serialize_due(e) for e in missed_raw[:OBSERVATION_LIST_LIMIT]],
            "er_anomalies": anomalies_serialized,
            "account_alerts": account_alerts,
        },
        "next_week_plan": {
            "period_start": next_week_start.isoformat(),
            "period_end": next_week_end.isoformat(),
            "scheduled_ideas": scheduled_ideas,
            "scheduled_targets": scheduled_targets,
        },
    }


def generate_report(
    session: Session,
    actor: Actor,
    *,
    period_start: date | None = None,
    timezone: str = "Asia/Shanghai",
    audit_actor: Actor | None = None,
    trigger: str = "manual",
    ip: str | None = None,
) -> Report:
    """Generate and upsert a weekly report on ``(owner_id, period_start)``, audit, and emit webhook."""
    now = utcnow()
    p_start, p_end = resolve_period(period_start, now=now, timezone=timezone)
    data = build_report_payload(
        session,
        actor,
        period_start=p_start,
        period_end=p_end,
        timezone=timezone,
        now=now,
    )
    body_md = render_markdown(p_start, p_end, data)

    row: dict[str, Any] = {
        "id": new_id(),
        "owner_id": actor.user_id,
        "period_start": p_start,
        "period_end": p_end,
        "body_md": body_md,
        "data": data,
        "created_at": now,
    }
    ops.upsert(
        session,
        Report,
        row,
        conflict_cols=["owner_id", "period_start"],
        update_cols=["period_end", "body_md", "data", "created_at"],
    )
    report = session.scalar(
        select(Report)
        .where(Report.owner_id == actor.user_id, Report.period_start == p_start)
        .execution_options(populate_existing=True)
    )
    assert report is not None

    effective_audit_actor = audit_actor if trigger == "scheduled" else actor
    audit.record(
        session,
        effective_audit_actor,
        "report.generated",
        target_type="report",
        target_id=report.id,
        ip=ip,
        period_start=p_start.isoformat(),
        period_end=p_end.isoformat(),
        published_count=data["summary"]["published_count"],
        trigger=trigger,
    )
    webhooks.emit_report_generated_event(session, report)
    return report


def generate_report_for_owner(
    db: Database,
    owner_id: uuid.UUID,
    *,
    period_start: date | None = None,
    timezone: str = "Asia/Shanghai",
) -> Report | None:
    """Worker entry point: generate the weekly report for an active user in one short write tx."""
    with db.session() as session:
        user = session.get(User, owner_id)
        if user is None or user.status != "active":
            return None
        scope_actor = Actor.human(user.id, user.role)
        report = generate_report(
            session,
            scope_actor,
            period_start=period_start,
            timezone=timezone,
            audit_actor=None,
            trigger="scheduled",
        )
        session.commit()
        return report


def weekly_report_due_items(db: Database, *, timezone: str) -> list[tuple[uuid.UUID, date, str]]:
    """Read-only Monday tick check: return ``(owner_id, period_start, idempotency_key)`` due items.

    Takes ZERO SQLite write locks when not Monday, when idle, or when reports already exist.
    """
    now = utcnow()
    local_now = now.astimezone(ZoneInfo(timezone))
    if local_now.weekday() != 0:
        return []

    target_period = local_now.date() - timedelta(days=7)
    with db.read_session() as session:
        active_users = set(session.scalars(select(User.id).where(User.status == "active")).all())
        if not active_users:
            return []

        account_owners = set(
            session.scalars(
                select(Account.owner_id).where(
                    Account.deleted_at.is_(None),
                    Account.owner_id.in_(active_users),
                )
            ).all()
        )
        content_owners = set(
            session.scalars(
                select(Content.owner_id).where(
                    Content.deleted_at.is_(None),
                    Content.owner_id.in_(active_users),
                )
            ).all()
        )
        eligible_ids = sorted(account_owners | content_owners, key=str)
        if not eligible_ids:
            return []

        already_reported = set(
            session.scalars(
                select(Report.owner_id).where(
                    Report.owner_id.in_(eligible_ids),
                    Report.period_start == target_period,
                )
            ).all()
        )
        candidates = [
            (uid, target_period, f"report.generate:{uid}:{target_period.isoformat()}")
            for uid in eligible_ids
            if uid not in already_reported
        ]
        if not candidates:
            return []

        existing_keys = set(
            session.scalars(
                select(Job.idempotency_key).where(Job.idempotency_key.in_([k for _, _, k in candidates]))
            ).all()
        )
        return [item for item in candidates if item[2] not in existing_keys]
