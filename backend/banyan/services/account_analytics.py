"""Account snapshots CRUD and account growth analytics (docs/04 §5–§6, docs/06 §8).

Synchronous like every service. Missing metrics stay ``None`` (never filled with 0), same-day
snapshots across sources resolve by trust priority (``api > mcp > import > manual``), and derived
analytics (30-day net gain, growth rate, median ER excluding null views, weekly cadence, and
rule-based anomalies) are computed in Python using ``BANYAN_TIMEZONE``.
"""

import statistics
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..db import ops
from ..errors import ApiError, not_found
from ..ids import new_id
from ..models import METRIC_SOURCES, Account, AccountSnapshot, PublishJob, PublishTarget
from . import accounts as account_service
from . import metrics as metrics_service
from .scope import owned

ACCOUNT_METRIC_FIELDS = (
    "followers",
    "following",
    "posts_count",
    "likes_total",
    "reads_total",
    "collects_total",
)
TRUST = metrics_service.TRUST
FOLLOWER_DECLINE_DAYS = 7
INACTIVE_PUBLISH_DAYS = 14
MISSING_SNAPSHOT_DAYS = 7
MAX_BIGINT = (1 << 63) - 1


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _local_today(timezone: str, now: datetime | None = None) -> date:
    return (now or utcnow()).astimezone(ZoneInfo(timezone)).date()


def _week_start(now: datetime, tz: ZoneInfo) -> datetime:
    local = now.astimezone(tz)
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday.astimezone(UTC)


# --- account snapshots CRUD ----------------------------------------------------------------------


def record_manual_snapshot(
    session: Session,
    actor: Actor,
    account_id: uuid.UUID,
    values: dict[str, int | None],
    *,
    captured_on: date | None = None,
    raw: dict[str, Any] | None = None,
    timezone: str = "Asia/Shanghai",
    ip: str | None = None,
) -> AccountSnapshot:
    """Upsert one manual snapshot on ``(account_id, captured_on, source='manual')``."""
    account = account_service.get_account(session, actor, account_id)
    numbers: dict[str, int | None] = {name: values.get(name) for name in ACCOUNT_METRIC_FIELDS}
    if all(v is None for v in numbers.values()):
        raise ApiError(422, "NO_METRICS", "Fill in at least one number")
    if any(v is not None and v < 0 for v in numbers.values()):
        raise ApiError(422, "INVALID_METRICS", "Numbers cannot be negative")
    if any(v is not None and v > MAX_BIGINT for v in numbers.values()):
        raise ApiError(422, "INVALID_METRICS", f"Numbers cannot exceed {MAX_BIGINT}")

    now = utcnow()
    today = _local_today(timezone, now)
    day = captured_on if captured_on is not None else today
    if day > today:
        raise ApiError(422, "CAPTURED_IN_FUTURE", "The snapshot date cannot be in the future")

    row: dict[str, Any] = {
        "id": new_id(),
        "account_id": account.id,
        "captured_on": day,
        **numbers,
        "source": "manual",
        "raw": dict(raw or {}),
        "import_id": None,
        "created_by": actor.user_id,
        "created_at": now,
    }
    ops.upsert(
        session,
        AccountSnapshot,
        row,
        conflict_cols=["account_id", "captured_on", "source"],
        update_cols=[*ACCOUNT_METRIC_FIELDS, "raw", "created_by"],
    )
    snapshot = session.scalar(
        select(AccountSnapshot)
        .where(
            AccountSnapshot.account_id == account.id,
            AccountSnapshot.captured_on == day,
            AccountSnapshot.source == "manual",
        )
        .execution_options(populate_existing=True)
    )
    assert snapshot is not None
    audit.record(
        session,
        actor,
        "account.snapshot_recorded",
        target_type="account",
        target_id=account.id,
        ip=ip,
        snapshot_id=str(snapshot.id),
        captured_on=day.isoformat(),
        source="manual",
    )
    return snapshot


def list_snapshots(
    session: Session,
    actor: Actor,
    account_id: uuid.UUID,
    *,
    since: date | None = None,
    until: date | None = None,
    source: str | None = None,
    limit: int = 90,
    offset: int = 0,
) -> tuple[list[AccountSnapshot], int]:
    """List snapshots for an owned account with optional date range and source filters."""
    account = account_service.get_account(session, actor, account_id)
    if since is not None and until is not None and since > until:
        raise ApiError(422, "INVALID_RANGE", "since must not be after until")
    if source is not None and source not in METRIC_SOURCES:
        raise ApiError(422, "INVALID_SOURCE", f"Unknown source '{source}'")

    query = select(AccountSnapshot).where(AccountSnapshot.account_id == account.id)
    if since is not None:
        query = query.where(AccountSnapshot.captured_on >= since)
    if until is not None:
        query = query.where(AccountSnapshot.captured_on <= until)
    if source is not None:
        query = query.where(AccountSnapshot.source == source)

    total = int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = session.scalars(
        query.order_by(
            AccountSnapshot.captured_on.desc(),
            AccountSnapshot.created_at.desc(),
            AccountSnapshot.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), total


def delete_snapshot(
    session: Session,
    actor: Actor,
    account_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    *,
    ip: str | None = None,
) -> None:
    """Delete a hand-entered (``source == 'manual'``) snapshot; collected/imported rows stay."""
    account = account_service.get_account(session, actor, account_id)
    snapshot = session.get(AccountSnapshot, snapshot_id)
    if snapshot is None or snapshot.account_id != account.id:
        raise not_found("Account snapshot")
    if snapshot.source != "manual":
        raise ApiError(409, "NOT_MANUAL", "Only hand-entered snapshots can be deleted")
    captured = snapshot.captured_on.isoformat()
    session.delete(snapshot)
    audit.record(
        session,
        actor,
        "account.snapshot_deleted",
        target_type="account",
        target_id=account.id,
        ip=ip,
        snapshot_id=str(snapshot_id),
        captured_on=captured,
    )


# --- account growth analytics & anomalies (docs/04 §6, docs/06 §8) -------------------------------


def resolve_daily_snapshots(snapshots: Sequence[AccountSnapshot]) -> list[AccountSnapshot]:
    """Resolve one snapshot per ``captured_on`` day by highest trust (``api > mcp > import > manual``)."""
    by_day: dict[date, list[AccountSnapshot]] = {}
    for snap in snapshots:
        by_day.setdefault(snap.captured_on, []).append(snap)
    resolved: list[AccountSnapshot] = []
    for day in sorted(by_day):
        winner = max(by_day[day], key=lambda s: (TRUST.get(s.source, 0), _aware(s.created_at), s.id))
        resolved.append(winner)
    return resolved


def _resolve_date_window(
    *,
    timezone: str,
    days: int,
    since: date | None,
    until: date | None,
    now: datetime,
) -> tuple[date, date]:
    today = _local_today(timezone, now)
    end_day = until if until is not None else today
    start_day = since if since is not None else end_day - timedelta(days=days - 1)
    if start_day > end_day:
        raise ApiError(422, "INVALID_RANGE", "since must not be after until")
    if (end_day - start_day).days > 366:
        raise ApiError(422, "RANGE_TOO_LARGE", "Date range cannot exceed 366 days")
    return start_day, end_day


def _build_account_item(
    account: Account,
    resolved: list[AccountSnapshot],
    targets_in_window: list[PublishTarget],
    post_snaps_by_target: dict[uuid.UUID, list[Any]],
    last_published_at: datetime | None,
    *,
    since: date,
    until: date,
    today: date,
    now: datetime,
    tz: ZoneInfo,
    cadence_weeks: int,
) -> dict[str, Any]:
    # 1. Growth series inside [since, until]
    series = [
        {
            "captured_on": s.captured_on,
            "source": s.source,
            "followers": s.followers,
            "following": s.following,
            "posts_count": s.posts_count,
            "likes_total": s.likes_total,
            "reads_total": s.reads_total,
            "collects_total": s.collects_total,
        }
        for s in resolved
        if since <= s.captured_on <= until
    ]

    # 2. Current followers, 30d net gain & growth rate (docs/04 §6)
    up_to_until = [s for s in resolved if s.captured_on <= until]
    latest_any = up_to_until[-1] if up_to_until else None
    with_followers = [s for s in up_to_until if s.followers is not None]
    current_snap = with_followers[-1] if with_followers else None
    base_cutoff = until - timedelta(days=30)
    prior_snaps = [s for s in with_followers if s.captured_on <= base_cutoff]
    base_snap = prior_snaps[-1] if prior_snaps else None

    current_followers = current_snap.followers if current_snap is not None else None
    followers_30d_ago = base_snap.followers if base_snap is not None else None
    net_gain_30d: int | None = None
    growth_rate_30d: float | None = None
    if current_followers is not None and followers_30d_ago is not None:
        net_gain_30d = current_followers - followers_30d_ago
        if followers_30d_ago > 0:
            growth_rate_30d = net_gain_30d / followers_30d_ago

    # 3. Last-30d posts and median ER (excluding posts missing views)
    ref_end_dt = (
        now
        if until >= today
        else datetime(until.year, until.month, until.day, 23, 59, 59, 999999, tzinfo=tz).astimezone(UTC)
    )
    window_30d_start = ref_end_dt - timedelta(days=30)
    recent_targets = [
        t
        for t in targets_in_window
        if t.published_at is not None and window_30d_start <= _aware(t.published_at) <= ref_end_dt
    ]
    ers: list[float] = []
    for target in recent_targets:
        best_snap = metrics_service.pick(post_snaps_by_target.get(target.id, ()), "latest")
        if best_snap is None:
            continue
        derived = metrics_service.derive(best_snap)
        if derived.er is not None:
            ers.append(derived.er)
    median_er = statistics.median(ers) if ers else None

    incomplete = latest_any is None or any(getattr(latest_any, f) is None for f in ACCOUNT_METRIC_FIELDS)
    card = {
        "account_id": account.id,
        "platform_code": account.platform_code,
        "display_name": account.display_name,
        "handle": account.handle,
        "status": account.status,
        "cadence": account.cadence,
        "current_followers": current_followers,
        "followers_30d_ago": followers_30d_ago,
        "net_gain_30d": net_gain_30d,
        "growth_rate_30d": growth_rate_30d,
        "posts_last_30d": len(recent_targets),
        "median_er_last_30d": median_er,
        "latest_snapshot_on": latest_any.captured_on if latest_any is not None else None,
        "latest_source": latest_any.source if latest_any is not None else None,
        "incomplete": incomplete,
    }

    # 4. Weekly publishing cadence (Monday-anchored in BANYAN_TIMEZONE)
    current_week = _week_start(ref_end_dt, tz)
    weekly_cadence: list[dict[str, Any]] = []
    for back in range(cadence_weeks - 1, -1, -1):
        w_start = current_week - timedelta(weeks=back)
        w_end = w_start + timedelta(weeks=1)
        count = sum(
            1
            for t in targets_in_window
            if t.published_at is not None and w_start <= _aware(t.published_at) < w_end
        )
        weekly_cadence.append(
            {
                "week_start": w_start,
                "week_start_date": w_start.astimezone(tz).date(),
                "posts": count,
            }
        )

    # 5. Rule-based anomaly alerts (docs/04 §6)
    alerts: list[dict[str, Any]] = []

    # Rule A: 7 consecutive snapshot days of follower decline
    consecutive_drops = 0
    for idx in range(len(with_followers) - 1, 0, -1):
        cur_f = with_followers[idx].followers
        prev_f = with_followers[idx - 1].followers
        assert cur_f is not None and prev_f is not None
        if cur_f < prev_f:
            consecutive_drops += 1
        else:
            break
    if consecutive_drops >= FOLLOWER_DECLINE_DAYS:
        start_snap = with_followers[-(consecutive_drops + 1)]
        end_snap = with_followers[-1]
        assert start_snap.followers is not None and end_snap.followers is not None
        alerts.append(
            {
                "account_id": account.id,
                "platform_code": account.platform_code,
                "display_name": account.display_name,
                "code": "follower_decline_7d",
                "severity": "warning",
                "message": (
                    f"Followers declined for {consecutive_drops} consecutive snapshot days "
                    f"({start_snap.followers} -> {end_snap.followers})"
                ),
                "details": {
                    "consecutive_days": consecutive_drops,
                    "from_date": start_snap.captured_on.isoformat(),
                    "to_date": end_snap.captured_on.isoformat(),
                    "delta": end_snap.followers - start_snap.followers,
                },
            }
        )

    # Rule B: no publish for >14 days (only if account has prior published posts)
    if last_published_at is not None:
        since_publish = now - _aware(last_published_at)
        if since_publish > timedelta(days=INACTIVE_PUBLISH_DAYS):
            alerts.append(
                {
                    "account_id": account.id,
                    "platform_code": account.platform_code,
                    "display_name": account.display_name,
                    "code": "inactive_publish",
                    "severity": "warning",
                    "message": f"No published posts in the last {since_publish.days} days",
                    "details": {
                        "days_since_publish": since_publish.days,
                        "last_published_at": _aware(last_published_at).isoformat(),
                    },
                }
            )

    # Rule C: missing account snapshots >7 days
    latest_overall = resolved[-1].captured_on if resolved else None
    if latest_overall is not None:
        days_missing = (today - latest_overall).days
        if days_missing > MISSING_SNAPSHOT_DAYS:
            alerts.append(
                {
                    "account_id": account.id,
                    "platform_code": account.platform_code,
                    "display_name": account.display_name,
                    "code": "missing_snapshots",
                    "severity": "warning",
                    "message": f"No account snapshots recorded for {days_missing} days",
                    "details": {
                        "days_missing": days_missing,
                        "last_snapshot_on": latest_overall.isoformat(),
                    },
                }
            )
    else:
        account_age = now - _aware(account.created_at)
        if account_age > timedelta(days=MISSING_SNAPSHOT_DAYS):
            alerts.append(
                {
                    "account_id": account.id,
                    "platform_code": account.platform_code,
                    "display_name": account.display_name,
                    "code": "missing_snapshots",
                    "severity": "warning",
                    "message": f"No account snapshots recorded in {account_age.days} days since creation",
                    "details": {
                        "days_missing": account_age.days,
                        "last_snapshot_on": None,
                    },
                }
            )

    return {
        "card": card,
        "series": series,
        "weekly_cadence": weekly_cadence,
        "alerts": alerts,
    }


def _compute_for_accounts(
    session: Session,
    actor: Actor,
    accounts_list: Sequence[Account],
    *,
    timezone: str,
    days: int = 90,
    since: date | None = None,
    until: date | None = None,
) -> dict[str, Any]:
    now = utcnow()
    tz = ZoneInfo(timezone)
    today = _local_today(timezone, now)
    start_day, end_day = _resolve_date_window(timezone=timezone, days=days, since=since, until=until, now=now)
    span_days = (end_day - start_day).days + 1
    cadence_weeks = max(4, min(52, (span_days + 6) // 7))

    if not accounts_list:
        return {
            "generated_at": now,
            "timezone": timezone,
            "since": start_day,
            "until": end_day,
            "accounts": [],
            "alerts": [],
        }

    account_ids = [a.id for a in accounts_list]

    # Load all snapshots up to today/end_day so 30d baselines and anomaly tails are exact.
    snap_rows = session.scalars(
        select(AccountSnapshot)
        .where(
            AccountSnapshot.account_id.in_(account_ids),
            AccountSnapshot.captured_on <= max(today, end_day),
        )
        .order_by(AccountSnapshot.captured_on, AccountSnapshot.created_at, AccountSnapshot.id)
    ).all()
    snaps_by_account: dict[uuid.UUID, list[AccountSnapshot]] = {aid: [] for aid in account_ids}
    for snap in snap_rows:
        snaps_by_account[snap.account_id].append(snap)

    # Latest publish time ever per account (for the >14d inactivity rule).
    last_pub_rows = session.execute(
        select(PublishTarget.account_id, func.max(PublishTarget.published_at))
        .join(PublishJob, PublishJob.id == PublishTarget.job_id)
        .where(
            PublishJob.created_by == actor.user_id,
            PublishTarget.account_id.in_(account_ids),
            PublishTarget.state == "success",
            PublishTarget.published_at.is_not(None),
        )
        .group_by(PublishTarget.account_id)
    ).all()
    last_published_map: dict[uuid.UUID, datetime | None] = {aid: last_dt for aid, last_dt in last_pub_rows}

    # Targets needed for last-30d ER + weekly cadence window.
    ref_end_dt = (
        now
        if end_day >= today
        else datetime(end_day.year, end_day.month, end_day.day, 23, 59, 59, 999999, tzinfo=tz).astimezone(UTC)
    )
    earliest_needed = min(
        ref_end_dt - timedelta(days=30),
        _week_start(ref_end_dt, tz) - timedelta(weeks=cadence_weeks - 1),
    )
    window_targets = list(
        session.scalars(
            select(PublishTarget)
            .join(PublishJob, PublishJob.id == PublishTarget.job_id)
            .where(
                PublishJob.created_by == actor.user_id,
                PublishTarget.account_id.in_(account_ids),
                PublishTarget.state == "success",
                PublishTarget.published_at.is_not(None),
                PublishTarget.published_at >= earliest_needed,
                PublishTarget.published_at <= ref_end_dt,
            )
            .order_by(PublishTarget.published_at, PublishTarget.id)
        ).all()
    )
    targets_by_account: dict[uuid.UUID, list[PublishTarget]] = {aid: [] for aid in account_ids}
    for target in window_targets:
        targets_by_account[target.account_id].append(target)

    post_snaps_by_target = metrics_service.snapshots_for(session, [t.id for t in window_targets])

    items: list[dict[str, Any]] = []
    all_alerts: list[dict[str, Any]] = []
    for account in accounts_list:
        resolved = resolve_daily_snapshots(snaps_by_account[account.id])
        item = _build_account_item(
            account,
            resolved,
            targets_by_account[account.id],
            post_snaps_by_target,
            last_published_map.get(account.id),
            since=start_day,
            until=end_day,
            today=today,
            now=now,
            tz=tz,
            cadence_weeks=cadence_weeks,
        )
        items.append(item)
        all_alerts.extend(item["alerts"])

    return {
        "generated_at": now,
        "timezone": timezone,
        "since": start_day,
        "until": end_day,
        "accounts": items,
        "alerts": all_alerts,
    }


def accounts_analytics(
    session: Session,
    actor: Actor,
    *,
    timezone: str,
    account_ids: Sequence[uuid.UUID] | None = None,
    platform: str | None = None,
    days: int = 90,
    since: date | None = None,
    until: date | None = None,
) -> dict[str, Any]:
    """Multi-account growth curves, comparison cards, weekly cadence, and anomaly alerts."""
    query = owned(select(Account).where(Account.deleted_at.is_(None)), Account.owner_id, actor)
    if platform is not None:
        query = query.where(Account.platform_code == platform)
    if account_ids:
        query = query.where(Account.id.in_(list(dict.fromkeys(account_ids))))
    accounts_list = list(
        session.scalars(query.order_by(Account.platform_code, Account.created_at, Account.id))
    )
    return _compute_for_accounts(
        session, actor, accounts_list, timezone=timezone, days=days, since=since, until=until
    )


def single_account_analytics(
    session: Session,
    actor: Actor,
    account_id: uuid.UUID,
    *,
    timezone: str,
    days: int = 90,
    since: date | None = None,
    until: date | None = None,
) -> dict[str, Any]:
    """Single-account growth curve, summary card, weekly cadence, and anomaly alerts."""
    account = account_service.get_account(session, actor, account_id)
    result = _compute_for_accounts(
        session, actor, [account], timezone=timezone, days=days, since=since, until=until
    )
    item = result["accounts"][0]
    return {
        "generated_at": result["generated_at"],
        "timezone": result["timezone"],
        "since": result["since"],
        "until": result["until"],
        "card": item["card"],
        "series": item["series"],
        "weekly_cadence": item["weekly_cadence"],
        "alerts": item["alerts"],
    }
