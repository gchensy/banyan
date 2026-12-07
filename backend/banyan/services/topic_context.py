"""Read-only context bundle for agent-assisted topic ideation (docs/06 §5, docs/08 §3.2).

Synchronous, portable SQL only, strictly scoped via ``owned()`` and never loads or exposes account
credentials or secrets. Reuses ``history_analytics`` and ``analytics`` helpers for rankings and
topic performance aggregation.
"""

import statistics
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, raiseload

from ..actors import Actor
from ..clock import utcnow
from ..errors import ApiError
from ..models import IDEA_STATUSES, Account, Bookmark, Idea, PostMetricSnapshot
from . import history_analytics
from .analytics import TOP_N, Post, _numbers
from .metrics import Derived
from .scope import owned
from .topic_suggestions import ACTIVE_ACCOUNT_STATUSES, OPEN_IDEA_STATUSES

DEFAULT_LOOKBACK_DAYS = 90
DEFAULT_IDEAS_LIMIT = 30
DEFAULT_BOOKMARKS_LIMIT = 20
DEFAULT_TOPICS_LIMIT = 10
MAX_IDEA_NOTE_LEN = 500


def _bound_note(note: str) -> str:
    if len(note) <= MAX_IDEA_NOTE_LEN:
        return note
    return f"{note[:MAX_IDEA_NOTE_LEN]}…"


def _resolve_post_metrics(post: Post, window: str) -> tuple[PostMetricSnapshot | None, Derived | None]:
    snap, derived = post.metrics(window)
    if snap is None and window != "latest":
        snap, derived = post.metrics("latest")
    return snap, derived


def _post_entry(post: Post, snap: PostMetricSnapshot, derived: Derived) -> dict[str, Any]:
    target = post.target
    content = target.variant.content
    return {
        "target_id": target.id,
        "content_id": content.id,
        "content_title": content.title,
        "platform_code": target.variant.platform_code,
        "account_id": target.account_id,
        "account_name": target.account.display_name,
        "topics": list(content.topics),
        "post_url": target.post_url,
        "published_at": post.published_at,
        "metrics": _numbers(snap, derived),
    }


def get_topic_context(
    session: Session,
    actor: Actor,
    *,
    window: str = "d7",
    days: int = DEFAULT_LOOKBACK_DAYS,
    ideas_limit: int = DEFAULT_IDEAS_LIMIT,
    bookmarks_limit: int = DEFAULT_BOOKMARKS_LIMIT,
    topics_limit: int = DEFAULT_TOPICS_LIMIT,
) -> dict[str, Any]:
    """Assemble a bounded, read-only topic ideation bundle for ``actor``."""
    if window not in history_analytics.VALID_WINDOWS:
        raise ApiError(422, "INVALID_WINDOW", f"Unknown metric window '{window}'")
    if not 1 <= days <= 365:
        raise ApiError(422, "INVALID_DAYS", "days must be between 1 and 365")
    if not 1 <= ideas_limit <= 100:
        raise ApiError(422, "INVALID_LIMIT", "ideas_limit must be between 1 and 100")
    if not 1 <= bookmarks_limit <= 50:
        raise ApiError(422, "INVALID_LIMIT", "bookmarks_limit must be between 1 and 50")
    if not 1 <= topics_limit <= 30:
        raise ApiError(422, "INVALID_LIMIT", "topics_limit must be between 1 and 30")

    now = utcnow()
    cutoff = now - timedelta(days=days)

    # 1. Active account profiles — explicitly skip loading credentials (never expose secrets).
    active_accounts = list(
        session.scalars(
            owned(
                select(Account)
                .options(raiseload(Account.credentials))
                .where(
                    Account.deleted_at.is_(None),
                    Account.status.in_(ACTIVE_ACCOUNT_STATUSES),
                ),
                Account.owner_id,
                actor,
            ).order_by(Account.platform_code, Account.created_at, Account.id)
        )
    )
    accounts_out = [
        {
            "id": acc.id,
            "platform_code": acc.platform_code,
            "display_name": acc.display_name,
            "handle": acc.handle,
            "status": acc.status,
            "positioning": acc.positioning,
            "cadence": acc.cadence,
            "notes": acc.notes,
        }
        for acc in active_accounts
    ]

    # 2. Published posts & high-performing topics (reusing history_analytics).
    all_posts = history_analytics.load_published_posts(session, actor)
    all_resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]] = {
        post.target.id: _resolve_post_metrics(post, window) for post in all_posts
    }

    all_ers = [
        derived.er for _, derived in all_resolved.values() if derived is not None and derived.er is not None
    ]
    baseline_median_er = statistics.median(all_ers) if all_ers else None

    ranked_recent: list[tuple[float, Post, PostMetricSnapshot, Derived]] = []
    for post in all_posts:
        if post.published_at < cutoff:
            continue
        snap, derived = all_resolved[post.target.id]
        if snap is not None and derived is not None and derived.er is not None:
            ranked_recent.append((derived.er, post, snap, derived))
    ranked_recent.sort(key=lambda item: (-item[0], -item[1].published_at.timestamp(), str(item[1].target.id)))

    top_posts = [_post_entry(post, snap, derived) for _, post, snap, derived in ranked_recent[:TOP_N]]
    # Same non-overlapping rule as analytics.overview: a post never appears in both lists.
    bottom_slice = ranked_recent[max(TOP_N, len(ranked_recent) - TOP_N) :]
    bottom_posts = [_post_entry(post, snap, derived) for _, post, snap, derived in reversed(bottom_slice)]

    topic_summary = history_analytics.build_by_topic(all_posts, all_resolved)["topics"]
    high_performing_topics: list[dict[str, Any]] = []
    for item in topic_summary:
        if item["median_er"] is None:
            continue
        last_pub = item["last_published_at"]
        days_since = max(0, int((now - last_pub).total_seconds() // 86400))
        high_performing_topics.append(
            {
                "topic": item["topic"],
                "content_count": item["content_count"],
                "post_count": item["post_count"],
                "median_er": item["median_er"],
                "best_platform": item["best_platform"],
                "last_published_at": last_pub,
                "days_since_last_covered": days_since,
            }
        )
        if len(high_performing_topics) >= topics_limit:
            break

    # 3. Ideas pool: counts by status + recent open ideas so agents avoid duplicates.
    counts_by_status: dict[str, int] = {st: 0 for st in IDEA_STATUSES}
    status_rows = session.execute(
        owned(select(Idea.status, func.count()).group_by(Idea.status), Idea.owner_id, actor)
    ).all()
    for st, cnt in status_rows:
        counts_by_status[str(st)] = int(cnt)
    open_ideas = list(
        session.scalars(
            owned(
                select(Idea).where(Idea.status.in_(OPEN_IDEA_STATUSES)),
                Idea.owner_id,
                actor,
            )
            .order_by(Idea.updated_at.desc(), Idea.id.desc())
            .limit(ideas_limit)
        )
    )
    ideas_pool = {
        "total": sum(counts_by_status.values()),
        "open_count": sum(counts_by_status[st] for st in OPEN_IDEA_STATUSES),
        "counts_by_status": counts_by_status,
        "open_ideas": [
            {
                "id": idea.id,
                "title": idea.title,
                "status": idea.status,
                "topics": list(idea.topics),
                "score": idea.score,
                "scheduled_for": idea.scheduled_for,
                "note": _bound_note(idea.note),
                "updated_at": idea.updated_at,
            }
            for idea in open_ideas
        ],
    }

    # 4. Recent bookmarks (including breakdown fields hook/structure/takeaway).
    bookmarks = list(
        session.scalars(
            owned(select(Bookmark), Bookmark.owner_id, actor)
            .order_by(Bookmark.updated_at.desc(), Bookmark.id.desc())
            .limit(bookmarks_limit)
        )
    )
    recent_bookmarks = [
        {
            "id": bm.id,
            "title": bm.title,
            "url": bm.url,
            "author": bm.author,
            "platform_code": bm.platform_code,
            "status": bm.status,
            "topics": list(bm.topics),
            "excerpt": bm.excerpt,
            "hook": bm.hook,
            "structure": bm.structure,
            "takeaway": bm.takeaway,
            "metrics": dict(bm.metrics),
            "created_at": bm.created_at,
        }
        for bm in bookmarks
    ]

    return {
        "generated_at": now,
        "window": window,
        "lookback_days": days,
        "baseline_median_er": baseline_median_er,
        "accounts": accounts_out,
        "top_posts": top_posts,
        "bottom_posts": bottom_posts,
        "ideas_pool": ideas_pool,
        "recent_bookmarks": recent_bookmarks,
        "high_performing_topics": high_performing_topics,
    }
