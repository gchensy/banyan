"""Cross-platform comparison, the overview and the CSV export (docs/06 §4.1, §5, §7; docs/10 §4).

P1 works from manually entered numbers, so everything here reads snapshots as they are: rates and
rankings only (a 小红书 "view" and a 知乎 "read" are not the same thing, so raw counts are never
added up across platforms), missing numbers stay missing, and a card without enough data says so
instead of guessing. The five-dimension history analysis is roadmap P3.
"""

import csv
import io
import statistics
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from ..actors import Actor
from ..clock import utcnow
from ..models import Account, ContentVariant, PostMetricSnapshot, PublishJob, PublishTarget
from . import contents, metrics
from .metrics import WINDOWS, Derived, derive, pick

TOP_N = 5
CADENCE_WEEKS = 4
TODO_LIMIT = 20
RECENT_FAILURES = timedelta(days=14)
# A window that closed longer ago than this is history, not a to-do: it can no longer be read in time.
MISSED_LOOKBACK = timedelta(days=14)
# The overview looks at recent posts only: rankings over the last 90 days, and the windows and the
# cadence need far less. History analysis (P3) is where all-time questions go.
OVERVIEW_PERIOD = timedelta(days=90)
RATES = ("er", "like_rate", "comment_rate", "save_rate")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Post:
    """A published target with what the analysis needs, read in one go."""

    target: PublishTarget
    snapshots: list[PostMetricSnapshot]

    @property
    def published_at(self) -> datetime:
        assert self.target.published_at is not None
        return _aware(self.target.published_at)

    def metrics(self, window: str) -> tuple[PostMetricSnapshot | None, Derived | None]:
        snapshot = pick(self.snapshots, window)
        return snapshot, derive(snapshot) if snapshot else None


def _owned_targets(session: Session, actor: Actor, *conditions: Any) -> list[PublishTarget]:
    query = (
        select(PublishTarget)
        .join(PublishJob, PublishJob.id == PublishTarget.job_id)
        .where(PublishJob.created_by == actor.user_id, *conditions)
        .options(
            joinedload(PublishTarget.variant).joinedload(ContentVariant.content),
            joinedload(PublishTarget.account),
            joinedload(PublishTarget.job),
        )
    )
    return list(session.scalars(query).unique())


def _posts(session: Session, actor: Actor, *conditions: Any) -> list[Post]:
    targets = _owned_targets(
        session, actor, PublishTarget.state == "success", PublishTarget.published_at.is_not(None), *conditions
    )
    by_target = metrics.snapshots_for(session, [t.id for t in targets])
    return [Post(t, by_target[t.id]) for t in targets]


def _post_ref(post: Post) -> dict[str, Any]:
    target = post.target
    content = target.variant.content
    return {
        "target_id": target.id,
        "job_id": target.job_id,
        "content_id": content.id,
        "content_title": content.title,
        "platform_code": target.variant.platform_code,
        "account_id": target.account_id,
        "account_name": target.account.display_name,
        "post_url": target.post_url,
        "published_at": post.published_at,
    }


def _numbers(snapshot: PostMetricSnapshot | None, derived: Derived | None) -> dict[str, Any] | None:
    if snapshot is None or derived is None:
        return None
    return {
        "window_kind": snapshot.window_kind,
        "captured_at": _aware(snapshot.captured_at),
        "source": snapshot.source,
        "views": derived.views,
        "likes": derived.likes,
        "comments": derived.comments,
        "shares": derived.shares,
        "saves": derived.saves,
        "er": derived.er,
        "like_rate": derived.like_rate,
        "comment_rate": derived.comment_rate,
        "save_rate": derived.save_rate,
        "partial": derived.partial,
    }


# --- one content across platforms ----------------------------------------------------------------


def content_performance(session: Session, actor: Actor, content_id: uuid.UUID, window: str) -> dict[str, Any]:
    """docs/06 §4.1: one row per published target; the best rate per column is marked. D+7 by default."""
    content = contents.get_content(session, actor, content_id)
    posts = _posts(session, actor, PublishTarget.variant.has(ContentVariant.content_id == content.id))
    posts.sort(key=lambda p: (p.published_at, p.target.variant.platform_code))
    rows = []
    for post in posts:
        snapshot, derived = post.metrics(window)
        rows.append(
            {**_post_ref(post), "metrics": _numbers(snapshot, derived), "snapshots": len(post.snapshots)}
        )
    best: dict[str, uuid.UUID | None] = {}
    for rate in RATES:
        scored = [
            (r["metrics"][rate], r["target_id"])
            for r in rows
            if r["metrics"] and r["metrics"][rate] is not None
        ]
        # A winner needs someone to beat: with one platform there is nothing to compare.
        best[rate] = max(scored, key=lambda pair: pair[0])[1] if len(scored) >= 2 else None
    return {"content_id": content.id, "title": content.title, "window": window, "rows": rows, "best": best}


# --- the overview --------------------------------------------------------------------------------


def _week_start(now: datetime, tz: ZoneInfo) -> datetime:
    local = now.astimezone(tz)
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday.astimezone(UTC)


def _collection(posts: Sequence[Post], now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Windows open now with no reading yet (enter them now), and windows that closed without one."""
    due: list[dict[str, Any]] = []
    missed: list[dict[str, Any]] = []
    for post in posts:
        have = {s.window_kind for s in post.snapshots}
        for kind, (start, end) in WINDOWS.items():
            if kind in have:
                continue
            opens, closes = post.published_at + start, post.published_at + end
            entry = {**_post_ref(post), "window_kind": kind, "closes_at": closes}
            if opens <= now <= closes:
                due.append(entry)
            elif closes < now <= closes + MISSED_LOOKBACK:
                missed.append(entry)
    due.sort(key=lambda e: e["closes_at"])
    missed.sort(key=lambda e: e["closes_at"], reverse=True)
    return due, missed


def overview(session: Session, actor: Actor, timezone: str) -> dict[str, Any]:
    """docs/06 §5 and docs/10 §4: the cards, this week's posts and the to-do list. Weeks start on
    Monday in BANYAN_TIMEZONE."""
    now = utcnow()
    tz = ZoneInfo(timezone)
    week_start = _week_start(now, tz)
    posts = _posts(session, actor, PublishTarget.published_at >= now - OVERVIEW_PERIOD)

    # Top / bottom 5 by D+7 ER, among posts at least 7 days old.
    ranked = []
    for post in posts:
        if post.published_at > now - timedelta(days=7):
            continue
        snapshot, derived = post.metrics("d7")
        if derived is not None and derived.er is not None:
            ranked.append((derived.er, post, snapshot, derived))
    ranked.sort(key=lambda item: item[0], reverse=True)

    def entry(item: tuple[float, Post, PostMetricSnapshot | None, Derived]) -> dict[str, Any]:
        return {**_post_ref(item[1]), "metrics": _numbers(item[2], item[3])}

    top = [entry(item) for item in ranked[:TOP_N]]
    # Bottom is what Top did not take: with 7 posts, the worst 2, never a post in both lists.
    bottom = [entry(item) for item in reversed(ranked[max(TOP_N, len(ranked) - TOP_N) :])]

    # Best platform this week: median ER of this week's posts (latest reading), with ≥ 2 platforms.
    this_week = [p for p in posts if p.published_at >= week_start]
    by_platform: dict[str, list[float]] = {}
    for post in this_week:
        _, derived = post.metrics("latest")
        if derived is not None and derived.er is not None:
            by_platform.setdefault(post.target.variant.platform_code, []).append(derived.er)
    medians = {code: statistics.median(values) for code, values in by_platform.items()}
    best_platform = (
        {
            "platform_code": max(medians, key=lambda code: medians[code]),
            "median_er": max(medians.values()),
            "medians": medians,
        }
        if len(medians) >= 2
        else None
    )

    # Cadence: posts and distinct contents per week, the last four weeks, oldest first.
    cadence = []
    for back in range(CADENCE_WEEKS - 1, -1, -1):
        start = week_start - timedelta(weeks=back)
        end = start + timedelta(weeks=1)
        in_week = [p for p in posts if start <= p.published_at < end]
        cadence.append(
            {
                "week_start": start,
                "week_start_date": start.astimezone(tz).date(),
                "posts": len(in_week),
                "contents": len({p.target.variant.content_id for p in in_week}),
            }
        )

    from .history_analytics import build_topic_series

    due, missed = _collection(posts, now)
    d7_resolved = {post.target.id: post.metrics("d7") for post in posts}
    series = build_topic_series(posts, d7_resolved)
    week_rows = []
    for post in sorted(this_week, key=lambda p: p.published_at, reverse=True):
        snapshot, derived = post.metrics("latest")
        week_rows.append({**_post_ref(post), "metrics": _numbers(snapshot, derived)})

    return {
        "generated_at": now,
        "timezone": timezone,
        "week_start": week_start,
        "week_start_date": week_start.astimezone(tz).date(),
        "cards": {
            "top": top,
            "bottom": bottom,
            "ranked_posts": len(ranked),
            "best_platform": best_platform,
            "series": series,
            "cadence": cadence,
            "metrics_due": len(due),
            "metrics_missed": len(missed),
        },
        "this_week": week_rows,
        "todo": _todo(session, actor, now, due, missed),
    }


def _target_ref(target: PublishTarget) -> dict[str, Any]:
    content = target.variant.content
    return {
        "target_id": target.id,
        "job_id": target.job_id,
        "content_id": content.id,
        "content_title": content.title,
        "platform_code": target.variant.platform_code,
        "account_name": target.account.display_name,
        "state": target.state,
        "scheduled_at": _aware(target.scheduled_at) if target.scheduled_at is not None else None,
        "error": target.error,
        "error_code": target.error_code,
        "error_params": target.error_params,
        "updated_at": _aware(target.updated_at),
    }


def _todo(
    session: Session, actor: Actor, now: datetime, due: list[dict[str, Any]], missed: list[dict[str, Any]]
) -> dict[str, Any]:
    """What needs a person (docs/10 §4): confirmations, manual posts to publish and paste back,
    outcomes to check, recent failures, accounts to sign in again, numbers to enter."""
    waiting = _owned_targets(
        session,
        actor,
        PublishTarget.state.in_(("ready", "awaiting_manual", "unknown", "failed")),
        or_(PublishTarget.state != "failed", PublishTarget.updated_at >= now - RECENT_FAILURES),
    )

    def of(state: str) -> list[dict[str, Any]]:
        chosen = [t for t in waiting if t.state == state]
        if state == "failed":
            chosen = [t for t in chosen if t.job.status != "cancelled"]
        chosen.sort(key=lambda t: _aware(t.updated_at), reverse=True)
        return [_target_ref(t) for t in chosen[:TODO_LIMIT]]

    accounts = session.scalars(
        select(Account)
        .where(
            Account.owner_id == actor.user_id,
            Account.deleted_at.is_(None),
            Account.status.in_(("expiring", "expired")),
        )
        .order_by(Account.platform_code, Account.created_at)
    ).all()
    return {
        "confirm": of("ready"),
        "publish_manually": of("awaiting_manual"),
        "check_outcome": of("unknown"),
        "failed": of("failed"),
        "accounts": [
            {
                "account_id": a.id,
                "platform_code": a.platform_code,
                "display_name": a.display_name,
                "status": a.status,
            }
            for a in accounts
        ],
        "metrics_due": due[:TODO_LIMIT],
        "metrics_missed": missed[:TODO_LIMIT],
    }


# --- export --------------------------------------------------------------------------------------

CSV_COLUMNS = [
    "content_id",
    "content_title",
    "platform",
    "account",
    "post_url",
    "published_at",
    *(f"latest_{name}" for name in (*metrics.FIELDS, "er")),
    "latest_captured_at",
    *(f"d7_{name}" for name in (*metrics.FIELDS, "er")),
    "d7_captured_at",
]


def _cell(value: Any) -> Any:
    """Spreadsheets run cells that start with = + - @ as formulas; a post title must stay text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def export_csv(session: Session, actor: Actor) -> str:
    """docs/06 §7: one row per published target, the latest and the D+7 numbers. UTF-8 with a BOM so
    Excel reads the Chinese correctly."""
    out = io.StringIO()
    out.write("﻿")
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    posts = sorted(_posts(session, actor), key=lambda p: p.published_at)
    for post in posts:
        ref = _post_ref(post)
        row: list[Any] = [
            ref["content_id"],
            ref["content_title"],
            ref["platform_code"],
            ref["account_name"],
            ref["post_url"],
            ref["published_at"].isoformat(),
        ]
        for window in ("latest", "d7"):
            snapshot, derived = post.metrics(window)
            if derived is None or snapshot is None:
                row.extend([""] * (len(metrics.FIELDS) + 2))
                continue
            row.extend(
                "" if getattr(derived, name) is None else getattr(derived, name) for name in metrics.FIELDS
            )
            row.append("" if derived.er is None else round(derived.er, 6))
            row.append(_aware(snapshot.captured_at).isoformat())
        writer.writerow([_cell(value) for value in row])
    return out.getvalue()
