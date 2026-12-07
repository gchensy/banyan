"""5-dimension history analytics & top-posts queries (docs/06 §4–§5, §8).

Synchronous, read-only, portable SQL only. Missing metrics always remain ``None`` (never filled
with 0), same-window snapshot resolution follows trust priority (``api > mcp > import > manual``),
and timezone bucketing uses ``BANYAN_TIMEZONE`` in Python rather than dialect-specific SQL.
"""

import calendar
import math
import statistics
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..actors import Actor
from ..clock import utcnow
from ..errors import ApiError
from ..models import ContentVariant, PostMetricSnapshot, PublishJob, PublishTarget
from . import metrics as metrics_service
from .analytics import Post, _numbers, _post_ref
from .metrics import Derived
from .scope import owned

MIN_SERIES_CONTENTS = 3
MIN_HEATMAP_SAMPLE = 20
BEST_SLOTS_LIMIT = 3
ANOMALY_LOOKBACK_DAYS = 90
ANOMALY_MIN_BASELINE = 3
ANOMALY_HIGH_RATIO = 3.0
ANOMALY_LOW_RATIO = 0.3

FORMAT_ORDER: dict[str, int] = {"dynamic": 0, "article": 1, "video": 2, "x_thread": 3}
VALID_DIMENSIONS = frozenset({"all", "content", "platform", "topic", "format", "type", "time"})
VALID_GRANULARITIES = frozenset({"week", "month"})
VALID_WINDOWS = frozenset({"d1", "d7", "d30", "latest"})
VALID_TOP_METRICS = frozenset(
    {"er", "like_rate", "comment_rate", "save_rate", "views", "likes", "comments", "shares", "saves"}
)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def classify_format(target: PublishTarget) -> str:
    """docs/06 §4.4: content_type (dynamic/article/video) plus X thread (non-empty extra.thread)."""
    variant = target.variant
    extra = variant.extra if isinstance(variant.extra, dict) else {}
    thread = extra.get("thread")
    if (
        variant.platform_code == "x"
        and isinstance(thread, list)
        and any(isinstance(item, str) and item.strip() for item in thread)
    ):
        return "x_thread"
    return variant.content.content_type


def post_engagement(derived: Derived | None) -> int | None:
    """Sum of non-null interaction counts for a single post, or ``None`` if all four are missing."""
    if derived is None:
        return None
    present = [
        value
        for value in (derived.likes, derived.comments, derived.shares, derived.saves)
        if value is not None
    ]
    return sum(present) if present else None


def _sum_optional(values: Sequence[int | None]) -> int | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _percentile(sorted_values: Sequence[float], p: float) -> float:
    """R-7 linear-interpolation quantile over a non-empty sorted sequence."""
    n = len(sorted_values)
    assert n >= 1
    if n == 1:
        return float(sorted_values[0])
    pos = p * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac)


def compute_boxplot(values: Sequence[float]) -> dict[str, Any] | None:
    """Compute boxplot quartiles (min, q1, median, q3, max, count) over non-null ER values."""
    if not values:
        return None
    xs = sorted(float(v) for v in values)
    return {
        "count": len(xs),
        "min": xs[0],
        "q1": _percentile(xs, 0.25),
        "median": _percentile(xs, 0.5),
        "q3": _percentile(xs, 0.75),
        "max": xs[-1],
    }


def _resolve_date_bounds(
    *,
    timezone: str,
    since: date | None,
    until: date | None,
    days: int | None,
    now: datetime,
) -> tuple[date | None, date | None, datetime | None, datetime | None]:
    tz = ZoneInfo(timezone)
    today = now.astimezone(tz).date()
    start_day = since
    end_day = until
    if days is not None and start_day is None:
        anchor = end_day if end_day is not None else today
        start_day = anchor - timedelta(days=days - 1)
        if end_day is None:
            end_day = anchor
    if start_day is not None and end_day is not None and start_day > end_day:
        raise ApiError(422, "INVALID_RANGE", "since must not be after until")
    start_utc = (
        datetime(start_day.year, start_day.month, start_day.day, 0, 0, 0, tzinfo=tz).astimezone(UTC)
        if start_day is not None
        else None
    )
    end_utc = (
        datetime(end_day.year, end_day.month, end_day.day, 23, 59, 59, 999999, tzinfo=tz).astimezone(UTC)
        if end_day is not None
        else None
    )
    return start_day, end_day, start_utc, end_utc


def load_published_posts(
    session: Session,
    actor: Actor,
    *,
    platform: str | None = None,
    account_id: uuid.UUID | None = None,
    account_ids: Sequence[uuid.UUID] | None = None,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
) -> list[Post]:
    """Load owned published targets and their metric snapshots via ``owned()`` in two portable queries."""
    stmt = owned(
        select(PublishTarget)
        .join(PublishJob, PublishJob.id == PublishTarget.job_id)
        .where(
            PublishTarget.state == "success",
            PublishTarget.published_at.is_not(None),
        ),
        PublishJob.created_by,
        actor,
    )
    if platform is not None:
        stmt = stmt.join(ContentVariant, ContentVariant.id == PublishTarget.variant_id).where(
            ContentVariant.platform_code == platform
        )
    if account_id is not None:
        stmt = stmt.where(PublishTarget.account_id == account_id)
    if account_ids is not None:
        unique_ids = list(dict.fromkeys(account_ids))
        if not unique_ids:
            return []
        stmt = stmt.where(PublishTarget.account_id.in_(unique_ids))
    if start_utc is not None:
        stmt = stmt.where(PublishTarget.published_at >= start_utc)
    if end_utc is not None:
        stmt = stmt.where(PublishTarget.published_at <= end_utc)

    stmt = stmt.options(
        joinedload(PublishTarget.variant).joinedload(ContentVariant.content),
        joinedload(PublishTarget.account),
        joinedload(PublishTarget.job),
    ).order_by(PublishTarget.published_at.asc(), PublishTarget.id.asc())

    targets = list(session.scalars(stmt).unique())
    by_target = metrics_service.snapshots_for(session, [t.id for t in targets])
    return [Post(t, by_target[t.id]) for t in targets]


# --- Dimension 1: By Content (cross-platform comparison) -----------------------------------------


def build_by_content(
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
) -> list[dict[str, Any]]:
    by_content_id: dict[uuid.UUID, list[Post]] = defaultdict(list)
    for post in posts:
        by_content_id[post.target.variant.content_id].append(post)

    items: list[dict[str, Any]] = []
    for content_id, group in by_content_id.items():
        group_sorted = sorted(
            group,
            key=lambda p: (p.target.variant.platform_code, p.published_at, str(p.target.id)),
        )
        content = group_sorted[0].target.variant.content
        cells: list[dict[str, Any]] = []
        scored: list[tuple[float, str, uuid.UUID]] = []
        incomplete = False
        for post in group_sorted:
            snap, derived = resolved[post.target.id]
            nums = _numbers(snap, derived)
            cells.append({**_post_ref(post), "metrics": nums})
            if derived is None or derived.er is None or derived.partial:
                incomplete = True
            if derived is not None and derived.er is not None:
                scored.append((derived.er, post.target.variant.platform_code, post.target.id))

        winner_target_id: uuid.UUID | None = None
        winner_platform: str | None = None
        if len(scored) >= 2:
            # Deterministic tie-break: highest ER, then lexicographically first platform_code & id.
            scored.sort(key=lambda item: (-item[0], item[1], str(item[2])))
            _, winner_platform, winner_target_id = scored[0]

        earliest_pub = min(p.published_at for p in group_sorted)
        items.append(
            {
                "content_id": content_id,
                "title": content.title,
                "content_type": content.content_type,
                "topics": list(content.topics),
                "published_at": earliest_pub,
                "platforms": cells,
                "winner_target_id": winner_target_id,
                "winner_platform": winner_platform,
                "incomplete": incomplete,
            }
        )

    items.sort(key=lambda item: (item["published_at"], str(item["content_id"])), reverse=True)
    return items


# --- Dimension 2: By Platform --------------------------------------------------------------------


def build_by_platform(
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
) -> list[dict[str, Any]]:
    grouped: dict[str, list[Post]] = defaultdict(list)
    for post in posts:
        grouped[post.target.variant.platform_code].append(post)

    items: list[dict[str, Any]] = []
    for platform_code, group in grouped.items():
        views_list: list[int | None] = []
        likes_list: list[int | None] = []
        comments_list: list[int | None] = []
        shares_list: list[int | None] = []
        saves_list: list[int | None] = []
        eng_list: list[int | None] = []
        ers: list[float] = []
        like_rates: list[float] = []
        comment_rates: list[float] = []
        save_rates: list[float] = []
        posts_with_metrics = 0
        incomplete = False

        for post in group:
            snap, derived = resolved[post.target.id]
            if snap is None or derived is None:
                incomplete = True
                continue
            posts_with_metrics += 1
            views_list.append(derived.views)
            likes_list.append(derived.likes)
            comments_list.append(derived.comments)
            shares_list.append(derived.shares)
            saves_list.append(derived.saves)
            eng_list.append(post_engagement(derived))
            if derived.partial or derived.er is None:
                incomplete = True
            if derived.er is not None:
                ers.append(derived.er)
            if derived.like_rate is not None:
                like_rates.append(derived.like_rate)
            if derived.comment_rate is not None:
                comment_rates.append(derived.comment_rate)
            if derived.save_rate is not None:
                save_rates.append(derived.save_rate)

        items.append(
            {
                "platform_code": platform_code,
                "posts": len(group),
                "posts_with_metrics": posts_with_metrics,
                "posts_with_er": len(ers),
                "total_views": _sum_optional(views_list),
                "total_likes": _sum_optional(likes_list),
                "total_comments": _sum_optional(comments_list),
                "total_shares": _sum_optional(shares_list),
                "total_saves": _sum_optional(saves_list),
                "total_engagement": _sum_optional(eng_list),
                "median_er": statistics.median(ers) if ers else None,
                "mean_er": statistics.fmean(ers) if ers else None,
                "median_like_rate": statistics.median(like_rates) if like_rates else None,
                "median_comment_rate": statistics.median(comment_rates) if comment_rates else None,
                "median_save_rate": statistics.median(save_rates) if save_rates else None,
                "boxplot": compute_boxplot(ers),
                "incomplete": incomplete,
            }
        )

    items.sort(
        key=lambda item: (
            item["median_er"] is None,
            -(item["median_er"] if item["median_er"] is not None else 0.0),
            item["platform_code"],
        )
    )
    return items


# --- Dimension 3: By Topic, Tag & Series (>= 3 contents) -----------------------------------------


def _series_trend_direction(ers: Sequence[float]) -> str:
    if len(ers) < 2:
        return "insufficient"
    mid = len(ers) // 2
    first_half = statistics.median(ers[:mid])
    second_half = statistics.median(ers[mid:])
    if first_half == 0:
        return "up" if second_half > 0 else "flat"
    rel = (second_half - first_half) / first_half
    if rel > 0.05:
        return "up"
    if rel < -0.05:
        return "down"
    return "flat"


def build_topic_series(
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
) -> list[dict[str, Any]]:
    """docs/06 §5: ER progression per topic across contents for topics with >= 3 published contents."""
    # Map normalized topic -> display name + content_id -> list[Post]
    topic_labels: dict[str, str] = {}
    by_topic_content: dict[str, dict[uuid.UUID, list[Post]]] = defaultdict(lambda: defaultdict(list))

    for post in posts:
        content = post.target.variant.content
        seen_in_post: set[str] = set()
        for raw_topic in content.topics:
            label = raw_topic.strip()
            if not label:
                continue
            key = label.lower()
            if key in seen_in_post:
                continue
            seen_in_post.add(key)
            topic_labels.setdefault(key, label)
            by_topic_content[key][content.id].append(post)

    series_list: list[dict[str, Any]] = []
    for key, content_map in by_topic_content.items():
        if len(content_map) < MIN_SERIES_CONTENTS:
            continue
        points: list[dict[str, Any]] = []
        all_ers: list[float] = []
        for content_id, group in content_map.items():
            content = group[0].target.variant.content
            earliest_pub = min(p.published_at for p in group)
            ers_with_platform: list[tuple[float, str]] = []
            for post in group:
                _, derived = resolved[post.target.id]
                if derived is not None and derived.er is not None:
                    ers_with_platform.append((derived.er, post.target.variant.platform_code))
                    all_ers.append(derived.er)
            point_median = statistics.median([e for e, _ in ers_with_platform]) if ers_with_platform else None
            best_platform: str | None = None
            best_er: float | None = None
            if ers_with_platform:
                ers_with_platform.sort(key=lambda item: (-item[0], item[1]))
                best_er, best_platform = ers_with_platform[0]
            points.append(
                {
                    "content_id": content_id,
                    "content_title": content.title,
                    "published_at": earliest_pub,
                    "post_count": len(group),
                    "median_er": point_median,
                    "best_platform": best_platform,
                    "best_er": best_er,
                }
            )
        points.sort(key=lambda pt: (pt["published_at"], str(pt["content_id"])))
        point_ers = [pt["median_er"] for pt in points if pt["median_er"] is not None]
        series_list.append(
            {
                "topic": topic_labels[key],
                "content_count": len(points),
                "median_er": statistics.median(all_ers) if all_ers else None,
                "trend_direction": _series_trend_direction(point_ers),
                "points": points,
            }
        )

    series_list.sort(
        key=lambda s: (
            -s["content_count"],
            s["median_er"] is None,
            -(s["median_er"] if s["median_er"] is not None else 0.0),
            s["topic"],
        )
    )
    return series_list


def build_by_topic(
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
) -> dict[str, Any]:
    topic_labels: dict[str, str] = {}
    topic_posts: dict[str, list[Post]] = defaultdict(list)

    tag_labels: dict[str, str] = {}
    tag_posts: dict[str, list[Post]] = defaultdict(list)

    for post in posts:
        content = post.target.variant.content
        seen_topics: set[str] = set()
        for raw_topic in content.topics:
            label = raw_topic.strip()
            if not label:
                continue
            key = label.lower()
            if key in seen_topics:
                continue
            seen_topics.add(key)
            topic_labels.setdefault(key, label)
            topic_posts[key].append(post)

        seen_tags: set[str] = set()
        for raw_tag in post.target.variant.tags:
            label = raw_tag.strip()
            if not label:
                continue
            key = label.lower()
            if key in seen_tags:
                continue
            seen_tags.add(key)
            tag_labels.setdefault(key, label)
            tag_posts[key].append(post)

    topic_items: list[dict[str, Any]] = []
    for key, group in topic_posts.items():
        content_ids = {p.target.variant.content_id for p in group}
        ers: list[float] = []
        per_platform: dict[str, list[float]] = defaultdict(list)
        incomplete = False
        for post in group:
            _, derived = resolved[post.target.id]
            if derived is None or derived.er is None or derived.partial:
                incomplete = True
            if derived is not None and derived.er is not None:
                ers.append(derived.er)
                per_platform[post.target.variant.platform_code].append(derived.er)

        best_platform: str | None = None
        best_platform_er: float | None = None
        if per_platform:
            ranked_platforms = [
                (statistics.median(vals), len(vals), code) for code, vals in per_platform.items()
            ]
            ranked_platforms.sort(key=lambda item: (-item[0], -item[1], item[2]))
            best_platform_er = ranked_platforms[0][0]
            best_platform = ranked_platforms[0][2]

        topic_items.append(
            {
                "topic": topic_labels[key],
                "content_count": len(content_ids),
                "post_count": len(group),
                "posts_with_er": len(ers),
                "median_er": statistics.median(ers) if ers else None,
                "mean_er": statistics.fmean(ers) if ers else None,
                "best_platform": best_platform,
                "best_platform_median_er": best_platform_er,
                "last_published_at": max(p.published_at for p in group),
                "incomplete": incomplete,
            }
        )
    topic_items.sort(
        key=lambda item: (
            item["median_er"] is None,
            -(item["median_er"] if item["median_er"] is not None else 0.0),
            -item["content_count"],
            item["topic"],
        )
    )

    tag_items: list[dict[str, Any]] = []
    for key, group in tag_posts.items():
        ers = []
        platforms = sorted({p.target.variant.platform_code for p in group})
        for post in group:
            _, derived = resolved[post.target.id]
            if derived is not None and derived.er is not None:
                ers.append(derived.er)
        tag_items.append(
            {
                "tag": tag_labels[key],
                "count": len(group),
                "posts_with_er": len(ers),
                "median_er": statistics.median(ers) if ers else None,
                "mean_er": statistics.fmean(ers) if ers else None,
                "platforms": platforms,
            }
        )
    tag_items.sort(
        key=lambda item: (
            -item["count"],
            item["median_er"] is None,
            -(item["median_er"] if item["median_er"] is not None else 0.0),
            item["tag"],
        )
    )

    return {
        "topics": topic_items,
        "tags": tag_items,
        "series": build_topic_series(posts, resolved),
    }


# --- Dimension 4: By Format (content_type + X thread) --------------------------------------------


def build_by_format(
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
) -> dict[str, Any]:
    by_fmt: dict[str, list[Post]] = defaultdict(list)
    by_cell: dict[tuple[str, str], list[Post]] = defaultdict(list)

    for post in posts:
        fmt = classify_format(post.target)
        by_fmt[fmt].append(post)
        by_cell[(post.target.variant.platform_code, fmt)].append(post)

    formats: list[dict[str, Any]] = []
    for fmt, group in sorted(by_fmt.items(), key=lambda pair: (FORMAT_ORDER.get(pair[0], 99), pair[0])):
        ers: list[float] = []
        incomplete = False
        for post in group:
            _, derived = resolved[post.target.id]
            if derived is None or derived.er is None or derived.partial:
                incomplete = True
            if derived is not None and derived.er is not None:
                ers.append(derived.er)
        formats.append(
            {
                "format_code": fmt,
                "posts": len(group),
                "posts_with_er": len(ers),
                "median_er": statistics.median(ers) if ers else None,
                "mean_er": statistics.fmean(ers) if ers else None,
                "incomplete": incomplete,
            }
        )

    heatmap: list[dict[str, Any]] = []
    for (platform_code, fmt), group in sorted(
        by_cell.items(), key=lambda pair: (pair[0][0], FORMAT_ORDER.get(pair[0][1], 99), pair[0][1])
    ):
        ers = []
        incomplete = False
        for post in group:
            _, derived = resolved[post.target.id]
            if derived is None or derived.er is None or derived.partial:
                incomplete = True
            if derived is not None and derived.er is not None:
                ers.append(derived.er)
        heatmap.append(
            {
                "platform_code": platform_code,
                "format_code": fmt,
                "posts": len(group),
                "posts_with_er": len(ers),
                "median_er": statistics.median(ers) if ers else None,
                "mean_er": statistics.fmean(ers) if ers else None,
                "incomplete": incomplete,
            }
        )

    return {"formats": formats, "heatmap": heatmap}


# --- Dimension 5: By Time, Weekday x Hour Heatmap, and 3x / 0.3x ER Anomalies --------------------


def _bucket_bounds(local_day: date, granularity: str) -> tuple[date, date]:
    if granularity == "month":
        start = date(local_day.year, local_day.month, 1)
        last_day = calendar.monthrange(local_day.year, local_day.month)[1]
        return start, date(local_day.year, local_day.month, last_day)
    monday = local_day - timedelta(days=local_day.weekday())
    return monday, monday + timedelta(days=6)


def _prev_bucket_start(start: date, granularity: str) -> date:
    if granularity == "month":
        if start.month == 1:
            return date(start.year - 1, 12, 1)
        return date(start.year, start.month - 1, 1)
    return start - timedelta(days=7)


def _pct_change(current: float | int | None, previous: float | int | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    return (current - previous) / previous


def build_time_trend(
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
    *,
    timezone: str,
    granularity: str,
) -> list[dict[str, Any]]:
    tz = ZoneInfo(timezone)
    grouped: dict[date, list[Post]] = defaultdict(list)
    bounds_map: dict[date, tuple[date, date]] = {}
    for post in posts:
        local_day = post.published_at.astimezone(tz).date()
        b_start, b_end = _bucket_bounds(local_day, granularity)
        bounds_map[b_start] = (b_start, b_end)
        grouped[b_start].append(post)

    raw_stats: dict[date, dict[str, Any]] = {}
    for b_start in sorted(grouped):
        group = grouped[b_start]
        ers: list[float] = []
        eng_values: list[int | None] = []
        incomplete = False
        for post in group:
            snap, derived = resolved[post.target.id]
            if snap is None or derived is None:
                incomplete = True
                continue
            eng_values.append(post_engagement(derived))
            if derived.partial or derived.er is None:
                incomplete = True
            if derived.er is not None:
                ers.append(derived.er)
        raw_stats[b_start] = {
            "period_start": b_start,
            "period_end": bounds_map[b_start][1],
            "posts": len(group),
            "posts_with_er": len(ers),
            "total_engagement": _sum_optional(eng_values),
            "median_er": statistics.median(ers) if ers else None,
            "incomplete": incomplete,
        }

    trend: list[dict[str, Any]] = []
    for b_start in sorted(raw_stats):
        cur = raw_stats[b_start]
        prev = raw_stats.get(_prev_bucket_start(b_start, granularity))
        posts_delta = cur["posts"] - prev["posts"] if prev is not None else None
        posts_change_pct = _pct_change(cur["posts"], prev["posts"]) if prev is not None else None
        eng_delta = (
            cur["total_engagement"] - prev["total_engagement"]
            if prev is not None
            and cur["total_engagement"] is not None
            and prev["total_engagement"] is not None
            else None
        )
        eng_change_pct = (
            _pct_change(cur["total_engagement"], prev["total_engagement"]) if prev is not None else None
        )
        er_delta = (
            cur["median_er"] - prev["median_er"]
            if prev is not None and cur["median_er"] is not None and prev["median_er"] is not None
            else None
        )
        er_change_pct = _pct_change(cur["median_er"], prev["median_er"]) if prev is not None else None
        trend.append(
            {
                **cur,
                "posts_delta": posts_delta,
                "posts_change_pct": posts_change_pct,
                "engagement_delta": eng_delta,
                "engagement_change_pct": eng_change_pct,
                "median_er_delta": er_delta,
                "median_er_change_pct": er_change_pct,
            }
        )
    return trend


def build_weekday_hour_heatmap(
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
    *,
    timezone: str,
) -> dict[str, Any]:
    """docs/06 §4.5: weekday x hour distribution in BANYAN_TIMEZONE with strict < 20 sample guard."""
    tz = ZoneInfo(timezone)
    grouped: dict[tuple[int, int], list[Post]] = defaultdict(list)
    total_with_er = 0

    for post in posts:
        local_dt = post.published_at.astimezone(tz)
        grouped[(local_dt.weekday(), local_dt.hour)].append(post)
        _, derived = resolved[post.target.id]
        if derived is not None and derived.er is not None:
            total_with_er += 1

    cells: list[dict[str, Any]] = []
    for (weekday, hour), group in sorted(grouped.items()):
        ers: list[float] = []
        for post in group:
            _, derived = resolved[post.target.id]
            if derived is not None and derived.er is not None:
                ers.append(derived.er)
        cells.append(
            {
                "weekday": weekday,
                "hour": hour,
                "posts": len(group),
                "posts_with_er": len(ers),
                "median_er": statistics.median(ers) if ers else None,
            }
        )

    sufficient = total_with_er >= MIN_HEATMAP_SAMPLE
    best_slots: list[dict[str, Any]] = []
    if sufficient:
        ranked = [cell for cell in cells if cell["median_er"] is not None]
        ranked.sort(
            key=lambda c: (
                -(c["median_er"] if c["median_er"] is not None else 0.0),
                -c["posts_with_er"],
                c["weekday"],
                c["hour"],
            )
        )
        best_slots = ranked[:BEST_SLOTS_LIMIT]

    return {
        "timezone": timezone,
        "total_posts": len(posts),
        "sample_size": total_with_er,
        "min_sample_size": MIN_HEATMAP_SAMPLE,
        "sufficient_sample": sufficient,
        "cells": cells,
        "best_slots": best_slots,
    }


def detect_er_anomalies(
    session: Session,
    actor: Actor,
    posts: Sequence[Post],
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]],
    *,
    window: str,
    reference_end: datetime,
) -> list[dict[str, Any]]:
    """docs/06 §4.6: flag single posts whose ER is > 3x or < 0.3x their account's 90-day median ER."""
    account_ids = sorted({p.target.account_id for p in posts})
    if not account_ids:
        return []

    baseline_start = reference_end - timedelta(days=ANOMALY_LOOKBACK_DAYS)
    baseline_posts = load_published_posts(
        session,
        actor,
        account_ids=account_ids,
        start_utc=baseline_start,
        end_utc=reference_end,
    )
    ers_by_account: dict[uuid.UUID, list[float]] = defaultdict(list)
    for bpost in baseline_posts:
        _, bderived = bpost.metrics(window)
        if bderived is not None and bderived.er is not None:
            ers_by_account[bpost.target.account_id].append(bderived.er)

    baselines: dict[uuid.UUID, tuple[float, int]] = {}
    for aid, ers in ers_by_account.items():
        if len(ers) >= ANOMALY_MIN_BASELINE:
            med = statistics.median(ers)
            if med > 0:
                baselines[aid] = (med, len(ers))

    anomalies: list[dict[str, Any]] = []
    for post in posts:
        baseline = baselines.get(post.target.account_id)
        if baseline is None:
            continue
        snap, derived = resolved[post.target.id]
        if snap is None or derived is None or derived.er is None:
            continue
        median_er, sample_size = baseline
        ratio = derived.er / median_er
        kind: str | None = None
        if ratio > ANOMALY_HIGH_RATIO:
            kind = "high"
        elif ratio < ANOMALY_LOW_RATIO:
            kind = "low"
        if kind is None:
            continue
        anomalies.append(
            {
                **_post_ref(post),
                "kind": kind,
                "er": derived.er,
                "baseline_median_er": median_er,
                "baseline_sample_size": sample_size,
                "ratio": ratio,
                "window_kind": snap.window_kind,
                "source": snap.source,
            }
        )

    anomalies.sort(key=lambda item: (item["published_at"], str(item["target_id"])), reverse=True)
    return anomalies


# --- Public entry points -------------------------------------------------------------------------


def history_analytics(
    session: Session,
    actor: Actor,
    *,
    timezone: str,
    dimension: str = "all",
    window: str = "d7",
    granularity: str = "week",
    platform: str | None = None,
    account_id: uuid.UUID | None = None,
    since: date | None = None,
    until: date | None = None,
    days: int | None = None,
) -> dict[str, Any]:
    """Compute all 5 history analytics dimensions (or a single requested dimension)."""
    if dimension not in VALID_DIMENSIONS:
        raise ApiError(422, "INVALID_DIMENSION", f"Unknown history dimension '{dimension}'")
    if window not in VALID_WINDOWS:
        raise ApiError(422, "INVALID_WINDOW", f"Unknown metric window '{window}'")
    if granularity not in VALID_GRANULARITIES:
        raise ApiError(422, "INVALID_GRANULARITY", f"Unknown granularity '{granularity}'")

    now = utcnow()
    start_day, end_day, start_utc, end_utc = _resolve_date_bounds(
        timezone=timezone, since=since, until=until, days=days, now=now
    )
    posts = load_published_posts(
        session,
        actor,
        platform=platform,
        account_id=account_id,
        start_utc=start_utc,
        end_utc=end_utc,
    )
    resolved: dict[uuid.UUID, tuple[PostMetricSnapshot | None, Derived | None]] = {
        post.target.id: post.metrics(window) for post in posts
    }
    posts_with_er = sum(
        1 for _, derived in resolved.values() if derived is not None and derived.er is not None
    )

    want_all = dimension == "all"
    by_content = build_by_content(posts, resolved) if (want_all or dimension == "content") else None
    by_platform = build_by_platform(posts, resolved) if (want_all or dimension == "platform") else None
    by_topic = build_by_topic(posts, resolved) if (want_all or dimension == "topic") else None
    by_format = build_by_format(posts, resolved) if (want_all or dimension in ("format", "type")) else None

    by_time: dict[str, Any] | None = None
    if want_all or dimension == "time":
        ref_end = min(end_utc, now) if end_utc is not None else now
        by_time = {
            "granularity": granularity,
            "trend": build_time_trend(posts, resolved, timezone=timezone, granularity=granularity),
            "heatmap": build_weekday_hour_heatmap(posts, resolved, timezone=timezone),
            "anomalies": detect_er_anomalies(
                session,
                actor,
                posts,
                resolved,
                window=window,
                reference_end=ref_end,
            ),
        }

    return {
        "generated_at": now,
        "timezone": timezone,
        "dimension": dimension,
        "window": window,
        "since": start_day,
        "until": end_day,
        "platform": platform,
        "account_id": account_id,
        "total_posts": len(posts),
        "posts_with_er": posts_with_er,
        "by_content": by_content,
        "by_platform": by_platform,
        "by_topic": by_topic,
        "by_format": by_format,
        "by_time": by_time,
    }


def top_posts(
    session: Session,
    actor: Actor,
    *,
    timezone: str,
    metric: str = "er",
    window_kind: str = "d7",
    order: str = "top",
    platform: str | None = None,
    since: date | None = None,
    until: date | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """docs/09 §2: top/bottom N published posts ranked by a chosen metric and snapshot window."""
    if metric not in VALID_TOP_METRICS:
        raise ApiError(422, "INVALID_METRIC", f"Unknown metric '{metric}'")
    if window_kind not in VALID_WINDOWS:
        raise ApiError(422, "INVALID_WINDOW", f"Unknown metric window '{window_kind}'")
    if order not in ("top", "bottom"):
        raise ApiError(422, "INVALID_ORDER", "order must be 'top' or 'bottom'")

    now = utcnow()
    start_day, end_day, start_utc, end_utc = _resolve_date_bounds(
        timezone=timezone, since=since, until=until, days=None, now=now
    )
    posts = load_published_posts(
        session,
        actor,
        platform=platform,
        start_utc=start_utc,
        end_utc=end_utc,
    )
    scored: list[tuple[float, Post, PostMetricSnapshot, Derived]] = []
    for post in posts:
        snap, derived = post.metrics(window_kind)
        if snap is None or derived is None:
            continue
        raw_val = getattr(derived, metric, None)
        if raw_val is None:
            continue
        scored.append((float(raw_val), post, snap, derived))

    reverse = order == "top"
    scored.sort(
        key=lambda item: (
            -item[0] if reverse else item[0],
            -item[1].published_at.timestamp(),
            str(item[1].target.id),
        )
    )

    items = [
        {
            **_post_ref(post),
            "metrics": _numbers(snap, derived),
            "metric_value": val,
        }
        for val, post, snap, derived in scored[:limit]
    ]
    return {
        "generated_at": now,
        "metric": metric,
        "window_kind": window_kind,
        "order": order,
        "platform": platform,
        "since": start_day,
        "until": end_day,
        "items": items,
    }
