"""Rule-based topic suggestions (docs/06 §5, docs/08 §3.2, docs/09 §2).

Pure deterministic rule engine:
  high-performing topics (median ER > user's overall median ER)
  x not covered in the last ``lookback_days`` days (default 60)
  x matched against active account profiles (positioning / notes / platform fit)
  -> written into ``ideas`` with ``status="inbox"`` (never auto-scheduled), deduplicated against
  existing open ideas, with data-backed rationale in ``note`` and ``idea.suggested`` audit logs.
"""

import re
import statistics
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..errors import ApiError
from ..models import Account, Idea
from . import history_analytics
from .analytics import Post
from .scope import owned

DEFAULT_LIMIT = 5
DEFAULT_LOOKBACK_DAYS = 60
OPEN_IDEA_STATUSES = ("inbox", "researching", "scheduled", "writing")
ACTIVE_ACCOUNT_STATUSES = ("active", "expiring")
_TOKEN_SPLIT_RE = re.compile(r"[\s/_,，、:：;；\-]+")


def _topic_matches_profile(topic_key: str, account: Account) -> bool:
    haystack = f"{account.display_name} {account.positioning} {account.notes or ''}".lower()
    if not haystack.strip():
        return False
    if topic_key in haystack:
        return True
    tokens = [tok for tok in _TOKEN_SPLIT_RE.split(topic_key) if len(tok) >= 2]
    return any(tok in haystack for tok in tokens)


def _match_accounts(
    topic_key: str,
    strong_platforms: set[str],
    best_platform: str | None,
    active_accounts: list[Account],
) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for account in active_accounts:
        profile_hit = _topic_matches_profile(topic_key, account)
        platform_hit = account.platform_code in strong_platforms
        if not profile_hit and not platform_hit:
            continue
        reasons: list[str] = []
        if profile_hit:
            reasons.append("profile")
        if platform_hit:
            reasons.append("platform")
        matched.append(
            {
                "account_id": account.id,
                "platform_code": account.platform_code,
                "display_name": account.display_name,
                "match_reasons": reasons,
                "_rank": (
                    int(profile_hit and platform_hit),
                    int(profile_hit),
                    int(account.platform_code == best_platform),
                    account.platform_code,
                    str(account.id),
                ),
            }
        )
    matched.sort(key=lambda item: item["_rank"], reverse=True)
    for item in matched:
        item.pop("_rank", None)
    return matched


def _compute_score(er_lift: float, days_since: int, lookback_days: int, has_profile_match: bool) -> int:
    lift_bonus = min(25.0, max(0.0, (er_lift - 1.0) * 20.0))
    profile_bonus = 10.0 if has_profile_match else 0.0
    gap_bonus = min(5.0, max(0.0, (days_since - lookback_days) / 30.0))
    return min(100, max(50, round(60.0 + lift_bonus + profile_bonus + gap_bonus)))


def _format_reason(
    *,
    topic: str,
    topic_median_er: float,
    baseline_median_er: float,
    er_lift: float,
    content_count: int,
    days_since: int,
    last_published_at: datetime,
    best_platform: str | None,
    matched_accounts: list[dict[str, Any]],
) -> str:
    accounts_desc = "、".join(
        f"{m['display_name']}({m['platform_code']}: {'+'.join(m['match_reasons'])})"
        for m in matched_accounts[:3]
    )
    platform_part = f"最佳平台 {best_platform}；" if best_platform else ""
    return (
        f"规则选题建议：话题「{topic}」历史 {content_count} 篇内容的中位互动率 "
        f"{topic_median_er:.2%}（个人整体中位数 {baseline_median_er:.2%}，高出 {er_lift:.2f}×），"
        f"已 {days_since} 天未覆盖（上次发布 {last_published_at.date().isoformat()}）。"
        f"{platform_part}匹配账号：{accounts_desc}。"
    )


def suggest_topics(
    session: Session,
    actor: Actor,
    *,
    limit: int = DEFAULT_LIMIT,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    window: str = "d7",
    dry_run: bool = False,
    ip: str | None = None,
) -> dict[str, Any]:
    """Identify high-ER uncovered topics matching active accounts and write inbox ideas."""
    if window not in history_analytics.VALID_WINDOWS:
        raise ApiError(422, "INVALID_WINDOW", f"Unknown metric window '{window}'")
    if not 1 <= limit <= 20:
        raise ApiError(422, "INVALID_LIMIT", "limit must be between 1 and 20")
    if not 1 <= lookback_days <= 365:
        raise ApiError(422, "INVALID_LOOKBACK", "lookback_days must be between 1 and 365")

    now = utcnow()
    cutoff = now - timedelta(days=lookback_days)
    posts = history_analytics.load_published_posts(session, actor)

    all_ers: list[float] = []
    topic_labels: dict[str, str] = {}
    topic_posts: dict[str, list[tuple[Post, float | None]]] = defaultdict(list)

    for post in posts:
        snap, derived = post.metrics(window)
        if snap is None and window != "latest":
            snap, derived = post.metrics("latest")
        er = derived.er if derived is not None else None
        if er is not None:
            all_ers.append(er)

        seen_topics: set[str] = set()
        for raw_topic in post.target.variant.content.topics:
            label = raw_topic.strip()
            if not label:
                continue
            key = label.lower()
            if key in seen_topics:
                continue
            seen_topics.add(key)
            topic_labels.setdefault(key, label)
            topic_posts[key].append((post, er))

    if not all_ers:
        return {
            "baseline_median_er": None,
            "lookback_days": lookback_days,
            "window": window,
            "created": [],
            "skipped": [],
        }

    baseline_median_er = statistics.median(all_ers)

    active_accounts = list(
        session.scalars(
            owned(
                select(Account).where(
                    Account.deleted_at.is_(None),
                    Account.status.in_(ACTIVE_ACCOUNT_STATUSES),
                ),
                Account.owner_id,
                actor,
            ).order_by(Account.platform_code, Account.created_at, Account.id)
        )
    )

    open_ideas = list(
        session.scalars(
            owned(
                select(Idea).where(Idea.status.in_(OPEN_IDEA_STATUSES)),
                Idea.owner_id,
                actor,
            )
        )
    )
    open_topics: set[str] = set()
    open_titles: set[str] = set()
    for existing in open_ideas:
        open_titles.add(existing.title.strip().lower())
        for raw_topic in existing.topics:
            cleaned = raw_topic.strip().lower()
            if cleaned:
                open_topics.add(cleaned)

    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for key, entries in sorted(topic_posts.items()):
        topic = topic_labels[key]
        ers = [er for _, er in entries if er is not None]
        if not ers:
            continue
        topic_median_er = statistics.median(ers)
        if topic_median_er <= baseline_median_er:
            continue

        last_published_at = max(post.published_at for post, _ in entries)
        if last_published_at >= cutoff:
            continue

        per_platform: dict[str, list[float]] = defaultdict(list)
        for post, er in entries:
            if er is not None:
                per_platform[post.target.variant.platform_code].append(er)

        best_platform: str | None = None
        strong_platforms: set[str] = set()
        if per_platform:
            ranked_platforms = [
                (statistics.median(vals), len(vals), code) for code, vals in per_platform.items()
            ]
            ranked_platforms.sort(key=lambda item: (-item[0], -item[1], item[2]))
            best_platform = ranked_platforms[0][2]
            strong_platforms = {
                code
                for med, _, code in ranked_platforms
                if med >= baseline_median_er or code == best_platform
            }

        matched_accounts = _match_accounts(key, strong_platforms, best_platform, active_accounts)
        if not matched_accounts:
            skipped.append({"topic": topic, "reason": "no_matching_account"})
            continue

        proposed_title = f"延伸选题：{topic}"[:200]
        if key in open_topics or proposed_title.lower() in open_titles:
            skipped.append({"topic": topic, "reason": "duplicate_open_idea"})
            continue

        days_since = max(lookback_days, int((now - last_published_at).total_seconds() // 86400))
        er_lift = topic_median_er / baseline_median_er if baseline_median_er > 0 else 1.0
        has_profile_match = any("profile" in m["match_reasons"] for m in matched_accounts)
        content_count = len({post.target.variant.content_id for post, _ in entries})
        score = _compute_score(er_lift, days_since, lookback_days, has_profile_match)
        reason = _format_reason(
            topic=topic,
            topic_median_er=topic_median_er,
            baseline_median_er=baseline_median_er,
            er_lift=er_lift,
            content_count=content_count,
            days_since=days_since,
            last_published_at=last_published_at,
            best_platform=best_platform,
            matched_accounts=matched_accounts,
        )
        candidates.append(
            {
                "topic": topic,
                "title": proposed_title,
                "reason": reason,
                "score": score,
                "median_er": topic_median_er,
                "baseline_median_er": baseline_median_er,
                "er_lift": er_lift,
                "content_count": content_count,
                "days_since_last_published": days_since,
                "last_published_at": last_published_at,
                "best_platform": best_platform,
                "matched_accounts": matched_accounts,
                "has_profile_match": has_profile_match,
            }
        )

    candidates.sort(
        key=lambda item: (
            -int(item["has_profile_match"]),
            -item["er_lift"],
            -item["days_since_last_published"],
            item["topic"],
        )
    )

    created: list[dict[str, Any]] = []
    for cand in candidates[:limit]:
        idea_obj: Idea | None = None
        if not dry_run:
            idea_obj = Idea(
                owner_id=actor.user_id,
                title=cand["title"],
                note=cand["reason"],
                status="inbox",
                topics=[cand["topic"]],
                score=cand["score"],
                scheduled_for=None,
            )
            session.add(idea_obj)
            session.flush()
            audit.record(
                session,
                actor,
                "idea.suggested",
                target_type="idea",
                target_id=idea_obj.id,
                ip=ip,
                topic=cand["topic"],
                median_er=round(cand["median_er"], 6),
                baseline_median_er=round(cand["baseline_median_er"], 6),
                er_lift=round(cand["er_lift"], 4),
                days_since_last_published=cand["days_since_last_published"],
                matched_account_ids=[str(m["account_id"]) for m in cand["matched_accounts"]],
            )
        created.append(
            {
                "idea": idea_obj,
                "topic": cand["topic"],
                "title": cand["title"],
                "reason": cand["reason"],
                "score": cand["score"],
                "median_er": cand["median_er"],
                "baseline_median_er": cand["baseline_median_er"],
                "er_lift": cand["er_lift"],
                "content_count": cand["content_count"],
                "days_since_last_published": cand["days_since_last_published"],
                "last_published_at": cand["last_published_at"],
                "best_platform": cand["best_platform"],
                "matched_accounts": cand["matched_accounts"],
            }
        )

    skipped.sort(key=lambda item: item["topic"])
    return {
        "baseline_median_er": baseline_median_er,
        "lookback_days": lookback_days,
        "window": window,
        "created": created,
        "skipped": skipped,
    }
