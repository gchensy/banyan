"""3-step CSV metric import and rollback (docs/04 §5, docs/09 §2).

Step 1 (``upload_csv``): reads multipart CSV up to 10 MiB, detects encoding (UTF-8 BOM, UTF-8,
UTF-16, GB18030/GBK) and delimiter (``,``, ``;``, ``\\t``), guesses Chinese & English header
mappings, stages the raw file in ``<data_dir>/imports/<id>.csv``, and creates a ``pending``
``metric_imports`` batch.

Step 2 (``preview_import``): parses and validates every row against the confirmed ``kind`` and
column ``mapping``, flags rows that will ``create`` vs ``overwrite`` existing data vs ``error``,
returns the first 10 preview rows with totals, and moves the batch to ``previewed``.

Step 3 (``commit_import``): writes valid rows inside a single DB transaction (``source = 'import'``).
**Critical rollback invariant (docs/04 §5)**: ``import_id = batch.id`` is stamped ONLY on newly
created rows; overwriting a pre-existing row updates its metric values WITHOUT modifying its
existing ``import_id`` so rollback deletes only rows created by this batch and never deletes
pre-existing overwritten rows.
"""

import csv
import io
import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload

from .. import audit
from ..actors import Actor
from ..clock import utcnow
from ..db import ops
from ..errors import ApiError, not_found
from ..ids import new_id
from ..models import (
    IMPORT_KINDS,
    IMPORT_STATUSES,
    Account,
    AccountSnapshot,
    MetricImport,
    PostMetricSnapshot,
    PublishJob,
    PublishTarget,
)
from ..platforms.registry import get_platform
from . import accounts as account_service
from . import metrics as metrics_service
from .account_analytics import ACCOUNT_METRIC_FIELDS
from .scope import get_owned, owned

MAX_CSV_BYTES = 10 * 1024 * 1024  # 10 MiB strict limit
MAX_CSV_ROWS = 50_000
MAX_BIGINT = (1 << 63) - 1
UPSERT_BATCH_SIZE = 500
PREVIEW_LIMIT = 10
SAMPLE_LIMIT = 5
_READ_CHUNK = 64 * 1024

ACCOUNT_ALLOWED_FIELDS = frozenset(
    {
        "captured_on",
        "account_handle",
        "platform_code",
        *ACCOUNT_METRIC_FIELDS,
    }
)
POST_ALLOWED_FIELDS = frozenset(
    {
        "target_id",
        "post_url",
        "external_id",
        "captured_at",
        *metrics_service.FIELDS,
    }
)

_NULL_TOKENS = frozenset({"", "-", "--", "—", "n/a", "na", "null", "none", "无"})

# Exact normalized-header aliases (Chinese + English) for auto-mapping.
_ACCOUNT_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "captured_on": (
        "captured_on",
        "capturedon",
        "date",
        "day",
        "stat_date",
        "statdate",
        "snapshot_date",
        "snapshotdate",
        "time",
        "日期",
        "统计日期",
        "数据日期",
        "采集日期",
        "时间",
    ),
    "followers": (
        "followers",
        "follower",
        "follower_count",
        "followers_count",
        "fans",
        "fans_count",
        "粉丝",
        "粉丝数",
        "粉丝总数",
        "关注者",
        "关注者数",
    ),
    "following": (
        "following",
        "following_count",
        "follows",
        "follow_count",
        "关注",
        "关注数",
        "正在关注",
    ),
    "posts_count": (
        "posts_count",
        "post_count",
        "posts",
        "tweet_count",
        "tweets",
        "notes_count",
        "video_count",
        "videos_count",
        "articles_count",
        "作品数",
        "笔记数",
        "帖子数",
        "文章数",
        "视频数",
        "投稿数",
        "推文数",
        "发布数",
        "内容数",
    ),
    "likes_total": (
        "likes_total",
        "total_likes",
        "liked_count",
        "likes",
        "like_count",
        "获赞",
        "获赞数",
        "总获赞",
        "总点赞",
        "点赞总数",
        "点赞",
        "点赞数",
        "赞同",
        "赞同数",
    ),
    "reads_total": (
        "reads_total",
        "views_total",
        "total_views",
        "total_reads",
        "impressions_total",
        "总阅读",
        "总播放",
        "总曝光",
        "总浏览",
        "阅读总量",
        "播放总量",
        "播放量",
        "阅读量",
    ),
    "collects_total": (
        "collects_total",
        "saves_total",
        "total_saves",
        "total_collects",
        "collected_count",
        "总收藏",
        "获收藏",
        "收藏总量",
        "收藏数",
        "收藏",
    ),
    "account_handle": (
        "account_handle",
        "handle",
        "username",
        "account",
        "账号",
        "账号名",
        "用户名",
    ),
    "platform_code": (
        "platform_code",
        "platform",
        "平台",
    ),
}

_POST_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "target_id": ("target_id", "目标id"),
    "post_url": (
        "post_url",
        "url",
        "link",
        "permalink",
        "tweet_url",
        "note_url",
        "video_url",
        "article_url",
        "链接",
        "帖子链接",
        "文章链接",
        "视频链接",
        "笔记链接",
        "原文链接",
    ),
    "external_id": (
        "external_id",
        "remote_id",
        "post_id",
        "tweet_id",
        "note_id",
        "video_id",
        "article_id",
        "bvid",
        "bv号",
        "帖子id",
        "笔记id",
        "视频id",
        "文章id",
    ),
    "captured_at": (
        "captured_at",
        "recorded_at",
        "timestamp",
        "datetime",
        "date",
        "time",
        "采集时间",
        "读数时间",
        "统计时间",
        "统计日期",
        "日期",
        "时间",
    ),
    "views": (
        "views",
        "view_count",
        "view",
        "impressions",
        "impression_count",
        "reads",
        "plays",
        "play_count",
        "播放量",
        "播放",
        "播放数",
        "阅读量",
        "阅读",
        "阅读数",
        "曝光",
        "曝光量",
        "展示",
        "展示量",
        "观看",
        "观看数",
        "浏览",
        "浏览量",
    ),
    "likes": (
        "likes",
        "like_count",
        "like",
        "upvotes",
        "点赞",
        "点赞数",
        "点赞量",
        "赞同",
        "赞同数",
        "喜欢",
        "喜欢数",
    ),
    "comments": (
        "comments",
        "comment_count",
        "comment",
        "replies",
        "reply_count",
        "评论",
        "评论数",
        "评论量",
        "回复",
        "回复数",
        "弹幕",
    ),
    "shares": (
        "shares",
        "share_count",
        "share",
        "reposts",
        "retweets",
        "retweet_count",
        "forward_count",
        "转发",
        "转发数",
        "转发量",
        "分享",
        "分享数",
        "分享量",
        "转帖",
        "转推",
    ),
    "saves": (
        "saves",
        "save_count",
        "save",
        "bookmarks",
        "bookmark_count",
        "collects",
        "collect_count",
        "favorites",
        "favourites",
        "收藏",
        "收藏数",
        "收藏量",
        "书签",
        "书签数",
    ),
}

_DATE_YMD_RE = re.compile(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$")
_DATETIME_SPACE_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?$")


# --- file staging & CSV decoding -----------------------------------------------------------------


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _safe_filename(raw_name: str | None) -> str:
    base = Path((raw_name or "").replace("\\", "/")).name
    cleaned = "".join(ch for ch in base if ord(ch) >= 0x20 and ch != "\x7f").strip()
    if not cleaned or cleaned in (".", ".."):
        return "import.csv"
    return cleaned[:255]


def _imports_dir(data_dir: Path) -> Path:
    path = (data_dir / "imports").resolve()
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _staged_path(data_dir: Path, import_id: uuid.UUID) -> Path:
    root = _imports_dir(data_dir)
    target = (root / f"{import_id}.csv").resolve()
    if not target.is_relative_to(root):
        raise ApiError(400, "INVALID_PATH", "Invalid staging path")
    return target


def _write_staged(path: Path, raw: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, raw)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _read_bounded(stream: BinaryIO, max_bytes: int = MAX_CSV_BYTES) -> bytes:
    buf = bytearray()
    while True:
        chunk = stream.read(_READ_CHUNK)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise ApiError(
                413,
                "FILE_TOO_LARGE",
                f"CSV file exceeds the {max_bytes // (1024 * 1024)} MiB limit",
            )
    if not buf:
        raise ApiError(422, "EMPTY_CSV", "The uploaded CSV file is empty")
    return bytes(buf)


def decode_csv_bytes(raw: bytes) -> tuple[str, str]:
    """Auto-detect encoding among ``utf-8-sig``, ``utf-16``, ``utf-8``, and ``gb18030`` (GBK)."""
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ApiError(422, "INVALID_CSV_ENCODING", "Invalid UTF-8 BOM CSV file") from error
        if "\x00" in text:
            raise ApiError(422, "INVALID_CSV_ENCODING", "CSV file appears to contain binary NUL bytes")
        return "utf-8-sig", text

    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError as error:
            raise ApiError(422, "INVALID_CSV_ENCODING", "Invalid UTF-16 CSV file") from error
        if "\x00" in text:
            raise ApiError(422, "INVALID_CSV_ENCODING", "CSV file appears to contain binary NUL bytes")
        return "utf-16", text

    try:
        text = raw.decode("utf-8")
        if "\x00" not in text:
            return "utf-8", text
    except UnicodeDecodeError:
        pass

    try:
        text = raw.decode("gb18030")
        if "\x00" not in text:
            return "gb18030", text
    except UnicodeDecodeError:
        pass

    raise ApiError(
        422,
        "INVALID_CSV_ENCODING",
        "Could not decode CSV file as UTF-8, UTF-16, or GB18030/GBK",
    )


def detect_delimiter(text: str) -> str:
    """Detect delimiter among ``,``, ``\\t``, and ``;`` by header/row column-count consistency."""
    sample_lines = [line for line in text.splitlines() if line.strip()][:20]
    if not sample_lines:
        return ","
    sample = "\n".join(sample_lines)
    candidates = (",", "\t", ";")
    best_delim = ","
    best_score: tuple[int, int, int] = (-1, -1, -1)
    priority = {",": 2, "\t": 1, ";": 0}

    for delim in candidates:
        try:
            parsed = [
                row for row in csv.reader(io.StringIO(sample), delimiter=delim) if any(c.strip() for c in row)
            ]
        except csv.Error:
            continue
        if not parsed:
            continue
        header_cols = len(parsed[0])
        if header_cols < 2:
            continue
        data_rows = parsed[1:]
        consistent = 1 if (not data_rows or all(len(r) == header_cols for r in data_rows)) else 0
        score = (consistent, header_cols, priority[delim])
        if score > best_score:
            best_score = score
            best_delim = delim
    return best_delim


@dataclass(frozen=True)
class ParsedCsv:
    encoding: str
    delimiter: str
    headers: list[str]
    rows: list[tuple[int, dict[str, str]]]  # (1-based CSV data row number starting at 2, row dict)


def parse_csv_bytes(raw: bytes) -> ParsedCsv:
    encoding, text = decode_csv_bytes(raw)
    delimiter = detect_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        raw_headers = next(reader)
    except StopIteration as error:
        raise ApiError(422, "EMPTY_CSV", "The CSV file has no header row") from error
    except csv.Error as error:
        raise ApiError(422, "INVALID_CSV", f"Malformed CSV header: {error}") from error

    headers: list[str] = []
    seen: dict[str, int] = {}
    for idx, cell in enumerate(raw_headers):
        clean = cell.lstrip("\ufeff").strip() or f"column_{idx + 1}"
        if clean in seen:
            seen[clean] += 1
            clean = f"{clean}_{seen[clean]}"
        else:
            seen[clean] = 1
        headers.append(clean)
    if not headers:
        raise ApiError(422, "INVALID_CSV", "The CSV file has no columns")

    rows: list[tuple[int, dict[str, str]]] = []
    try:
        for line_no, raw_row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in raw_row):
                continue
            if len(rows) >= MAX_CSV_ROWS:
                raise ApiError(
                    422,
                    "CSV_TOO_MANY_ROWS",
                    f"CSV exceeds the maximum supported limit of {MAX_CSV_ROWS} data rows",
                )
            padded = list(raw_row[: len(headers)]) + [""] * max(0, len(headers) - len(raw_row))
            row_dict = {headers[i]: padded[i].strip() for i in range(len(headers))}
            rows.append((line_no, row_dict))
    except csv.Error as error:
        raise ApiError(422, "INVALID_CSV", f"Malformed CSV: {error}") from error

    return ParsedCsv(encoding=encoding, delimiter=delimiter, headers=headers, rows=rows)


# --- header guessing & parsing helpers -----------------------------------------------------------


def _normalize_header(header: str) -> str:
    lowered = header.strip().lower()
    # Strip parenthetical units like "粉丝数(个)" or "Views (total)"
    lowered = re.sub(r"[（(][^）)]*[）)]", "", lowered).strip()
    return re.sub(r"[\s\-]+", "_", lowered)


def _guess_mapping_for_kind(headers: list[str], kind: str) -> dict[str, str]:
    aliases = _ACCOUNT_HEADER_ALIASES if kind == "account_snapshots" else _POST_HEADER_ALIASES
    reverse: dict[str, str] = {}
    for field, names in aliases.items():
        for alias in names:
            reverse[alias.lower()] = field
            reverse[re.sub(r"[\s_\-]+", "", alias.lower())] = field

    mapping: dict[str, str] = {}
    used_targets: set[str] = set()
    for header in headers:
        norm = _normalize_header(header)
        compact = re.sub(r"[\s_\-]+", "", norm)
        target = reverse.get(norm) or reverse.get(compact)
        if target is None:
            # Substring fallback for longer platform-exported headers (e.g. "账号粉丝数", "作品播放量").
            for field, names in aliases.items():
                if field in used_targets:
                    continue
                if any(len(alias) >= 2 and alias in norm for alias in names):
                    target = field
                    break
        if target is not None and target not in used_targets:
            mapping[header] = target
            used_targets.add(target)
    return mapping


def guess_kind_and_mapping(
    headers: list[str], *, preferred_kind: str | None = None
) -> tuple[str, dict[str, str]]:
    if preferred_kind in IMPORT_KINDS:
        return preferred_kind, _guess_mapping_for_kind(headers, preferred_kind)
    post_map = _guess_mapping_for_kind(headers, "post_metrics")
    acct_map = _guess_mapping_for_kind(headers, "account_snapshots")
    post_signals = set(post_map.values()) & {
        "post_url",
        "external_id",
        "target_id",
        "views",
        "comments",
        "shares",
        "saves",
    }
    acct_signals = set(acct_map.values()) & {
        "followers",
        "following",
        "posts_count",
        "likes_total",
        "reads_total",
        "collects_total",
    }
    if post_signals and len(post_signals) >= len(acct_signals):
        return "post_metrics", post_map
    return "account_snapshots", acct_map


def _parse_int_metric(raw: str | None, field_name: str) -> int | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if cleaned.lower() in _NULL_TOKENS:
        return None
    compact = cleaned.replace(",", "").replace("_", "").replace(" ", "")
    if re.fullmatch(r"-?\d+", compact):
        val = int(compact)
    elif re.fullmatch(r"-?\d+\.0+", compact):
        val = int(compact.split(".", 1)[0])
    else:
        raise ValueError(f"Invalid integer for {field_name}: {raw!r}")
    if val < 0:
        raise ValueError(f"{field_name} cannot be negative ({val})")
    if val > MAX_BIGINT:
        raise ValueError(f"{field_name} exceeds maximum 64-bit integer ({MAX_BIGINT})")
    return val


def _parse_date(raw: str, timezone: str) -> date:
    text = raw.strip()
    if not text:
        raise ValueError("Missing date")
    m = _DATE_YMD_RE.match(text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    dt = _parse_datetime(text, timezone)
    return dt.astimezone(ZoneInfo(timezone)).date()


def _parse_datetime(raw: str, timezone: str) -> datetime:
    text = raw.strip()
    if not text:
        raise ValueError("Missing timestamp")
    tz = ZoneInfo(timezone)
    m_date = _DATE_YMD_RE.match(text)
    if m_date:
        d = date(int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3)))
        now = utcnow()
        today_local = now.astimezone(tz).date()
        dt_local = datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=tz)
        if d == today_local and dt_local.astimezone(UTC) > now:
            return now
        return dt_local.astimezone(UTC)
    m_dt = _DATETIME_SPACE_RE.match(text)
    if m_dt:
        dt_local = datetime(
            int(m_dt.group(1)),
            int(m_dt.group(2)),
            int(m_dt.group(3)),
            int(m_dt.group(4)),
            int(m_dt.group(5)),
            int(m_dt.group(6) or 0),
            tzinfo=tz,
        )
        return dt_local.astimezone(UTC)
    iso = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(iso)
    except ValueError as error:
        raise ValueError(f"Invalid date/time: {raw!r}") from error
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz).astimezone(UTC)
    return parsed.astimezone(UTC)


def _normalize_url(url: str) -> str:
    cleaned = url.strip()
    parts = urlsplit(cleaned)
    if not parts.scheme or not parts.netloc:
        return cleaned.rstrip("/")
    path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}"


# --- validation & evaluation of rows -------------------------------------------------------------


def _validate_mapping(kind: str, mapping: Mapping[str, str], headers: list[str]) -> dict[str, str]:
    allowed = ACCOUNT_ALLOWED_FIELDS if kind == "account_snapshots" else POST_ALLOWED_FIELDS
    header_set = set(headers)
    cleaned: dict[str, str] = {}
    used_targets: set[str] = set()
    for csv_col, target in mapping.items():
        if not target or not target.strip():
            continue
        col = csv_col.strip()
        fld = target.strip()
        if col not in header_set:
            raise ApiError(422, "INVALID_MAPPING", f"CSV column '{col}' does not exist in the uploaded file")
        if fld not in allowed:
            raise ApiError(422, "INVALID_MAPPING", f"Field '{fld}' is not valid for import kind '{kind}'")
        if fld in used_targets:
            raise ApiError(422, "INVALID_MAPPING", f"Target field '{fld}' is mapped more than once")
        cleaned[col] = fld
        used_targets.add(fld)
    if not cleaned:
        raise ApiError(422, "INVALID_MAPPING", "Map at least one CSV column to a metric field")
    return cleaned


@dataclass(frozen=True)
class _EvaluatedAccountRow:
    row_number: int
    status: str  # create | overwrite | error
    values: dict[str, Any]
    error: str | None = None
    existing_id: uuid.UUID | None = None
    target_label: str | None = None
    account_id: uuid.UUID | None = None
    captured_on: date | None = None
    metrics: dict[str, int | None] | None = None


@dataclass(frozen=True)
class _EvaluatedPostRow:
    row_number: int
    status: str  # create | overwrite | error
    values: dict[str, Any]
    error: str | None = None
    existing_id: uuid.UUID | None = None
    target_label: str | None = None
    target_id: uuid.UUID | None = None
    window_kind: str | None = None
    captured_at: datetime | None = None
    metrics: dict[str, int | None] | None = None


def _evaluate_account_rows(
    session: Session,
    actor: Actor,
    parsed: ParsedCsv,
    mapping: dict[str, str],
    *,
    default_account: Account | None,
    platform_code: str | None,
    timezone: str,
) -> list[_EvaluatedAccountRow]:
    now = utcnow()
    today_local = now.astimezone(ZoneInfo(timezone)).date()
    user_accounts = list(
        session.scalars(owned(select(Account).where(Account.deleted_at.is_(None)), Account.owner_id, actor))
    )
    by_handle: dict[str, list[Account]] = {}
    for acct in user_accounts:
        if platform_code and acct.platform_code != platform_code:
            continue
        if acct.handle:
            key = acct.handle.strip().lstrip("@").lower()
            by_handle.setdefault(key, []).append(acct)
        if acct.display_name:
            by_handle.setdefault(acct.display_name.strip().lower(), []).append(acct)

    # Pre-load existing source="import" snapshots for user's accounts to flag overwrites accurately.
    acct_ids = [a.id for a in user_accounts]
    existing_map: dict[tuple[uuid.UUID, date], uuid.UUID] = {}
    if acct_ids:
        existing_rows = session.execute(
            select(AccountSnapshot.id, AccountSnapshot.account_id, AccountSnapshot.captured_on).where(
                AccountSnapshot.account_id.in_(acct_ids),
                AccountSnapshot.source == "import",
            )
        ).all()
        for snap_id, aid, day in existing_rows:
            existing_map[(aid, day)] = snap_id

    reverse_map = {target: col for col, target in mapping.items()}
    seen_in_file: set[tuple[uuid.UUID, date]] = set()
    evaluated: list[_EvaluatedAccountRow] = []

    for row_number, raw_row in parsed.rows:
        extracted = {target: raw_row.get(col, "") for col, target in mapping.items()}
        try:
            # Resolve account
            row_account = default_account
            raw_handle = extracted.get("account_handle", "").strip()
            row_platform = extracted.get("platform_code", "").strip()
            if platform_code and row_platform and row_platform != platform_code:
                raise ValueError(
                    f"Row platform '{row_platform}' does not match batch platform '{platform_code}'"
                )
            raw_platform = row_platform or platform_code
            if raw_handle:
                candidates = by_handle.get(raw_handle.lstrip("@").lower(), [])
                if raw_platform:
                    candidates = [c for c in candidates if c.platform_code == raw_platform]
                # Deduplicate by id
                uniq = list({c.id: c for c in candidates}.values())
                if len(uniq) == 1:
                    row_account = uniq[0]
                elif len(uniq) > 1:
                    raise ValueError(
                        f"Ambiguous account handle '{raw_handle}'; specify platform_code or account_id"
                    )
                else:
                    raise ValueError(f"Account '{raw_handle}' not found")
            if row_account is None:
                raise ValueError("No account specified; provide account_id or map an account_handle column")
            if raw_platform and row_account.platform_code != raw_platform:
                raise ValueError(
                    f"Row platform '{raw_platform}' does not match account platform "
                    f"'{row_account.platform_code}'"
                )

            # Resolve captured_on
            if "captured_on" not in reverse_map:
                raise ValueError("Mapping must include a date column for captured_on")
            day = _parse_date(extracted.get("captured_on", ""), timezone)
            if day > today_local:
                raise ValueError(f"Date {day.isoformat()} is in the future")

            # Parse metric numbers (missing stays None, NEVER 0)
            nums: dict[str, int | None] = {}
            for field in ACCOUNT_METRIC_FIELDS:
                nums[field] = _parse_int_metric(extracted.get(field), field) if field in reverse_map else None
            if all(v is None for v in nums.values()):
                raise ValueError("Row has no numeric metrics")

            snap_key = (row_account.id, day)
            existing_id = existing_map.get(snap_key)
            if existing_id is not None or snap_key in seen_in_file:
                row_status = "overwrite"
            else:
                row_status = "create"
                seen_in_file.add(snap_key)

            values_out: dict[str, Any] = {
                "account_id": str(row_account.id),
                "captured_on": day.isoformat(),
                **nums,
            }
            evaluated.append(
                _EvaluatedAccountRow(
                    row_number=row_number,
                    status=row_status,
                    values=values_out,
                    existing_id=existing_id,
                    target_label=f"{row_account.platform_code}:{row_account.display_name}",
                    account_id=row_account.id,
                    captured_on=day,
                    metrics=nums,
                )
            )
        except ValueError as error:
            evaluated.append(
                _EvaluatedAccountRow(
                    row_number=row_number,
                    status="error",
                    values=dict(extracted),
                    error=str(error),
                )
            )
    return evaluated


def _evaluate_post_rows(
    session: Session,
    actor: Actor,
    parsed: ParsedCsv,
    mapping: dict[str, str],
    *,
    default_account: Account | None,
    platform_code: str | None,
    timezone: str,
) -> list[_EvaluatedPostRow]:
    now = utcnow()
    query = (
        select(PublishTarget)
        .join(PublishJob, PublishJob.id == PublishTarget.job_id)
        .where(
            PublishJob.created_by == actor.user_id,
            PublishTarget.state == "success",
            PublishTarget.published_at.is_not(None),
        )
        .options(joinedload(PublishTarget.variant), joinedload(PublishTarget.account))
    )
    if default_account is not None:
        query = query.where(PublishTarget.account_id == default_account.id)
    targets = list(session.scalars(query).unique())
    if platform_code is not None:
        targets = [t for t in targets if t.variant.platform_code == platform_code]

    by_id: dict[uuid.UUID, PublishTarget] = {t.id: t for t in targets}
    by_url: dict[str, list[PublishTarget]] = {}
    by_ext: dict[str, list[PublishTarget]] = {}
    for target in targets:
        if target.post_url:
            by_url.setdefault(_normalize_url(target.post_url), []).append(target)
        if target.external_id:
            by_ext.setdefault(target.external_id.strip(), []).append(target)

    # Pre-load existing source="import" post snapshots for overwrite detection.
    existing_by_window: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
    existing_by_ts: dict[tuple[uuid.UUID, datetime], uuid.UUID] = {}
    if by_id:
        existing_snaps = session.scalars(
            select(PostMetricSnapshot)
            .join(PublishTarget, PublishTarget.id == PostMetricSnapshot.target_id)
            .join(PublishJob, PublishJob.id == PublishTarget.job_id)
            .where(
                PublishJob.created_by == actor.user_id,
                PostMetricSnapshot.source == "import",
            )
            .order_by(PostMetricSnapshot.created_at.desc(), PostMetricSnapshot.id.desc())
        ).all()
        for snap in existing_snaps:
            if snap.target_id not in by_id:
                continue
            if snap.window_kind != "custom":
                existing_by_window.setdefault((snap.target_id, snap.window_kind), snap.id)
            existing_by_ts.setdefault((snap.target_id, _aware(snap.captured_at)), snap.id)

    reverse_map = {target: col for col, target in mapping.items()}
    seen_keys: set[tuple[Any, ...]] = set()
    evaluated: list[_EvaluatedPostRow] = []

    for row_number, raw_row in parsed.rows:
        extracted = {target: raw_row.get(col, "") for col, target in mapping.items()}
        try:
            matched: PublishTarget | None = None
            raw_tid = extracted.get("target_id", "").strip()
            raw_url = extracted.get("post_url", "").strip()
            raw_ext = extracted.get("external_id", "").strip()

            if raw_tid:
                try:
                    matched = by_id.get(uuid.UUID(raw_tid))
                except ValueError as error:
                    raise ValueError(f"Invalid target_id UUID: {raw_tid!r}") from error
                if matched is None:
                    raise ValueError(f"Published target '{raw_tid}' not found")
            elif raw_url:
                matches = by_url.get(_normalize_url(raw_url), [])
                if len(matches) == 1:
                    matched = matches[0]
                elif len(matches) > 1:
                    raise ValueError(f"Multiple published targets match URL '{raw_url}'")
                else:
                    raise ValueError(f"No published target matches URL '{raw_url}'")
            elif raw_ext:
                matches = by_ext.get(raw_ext, [])
                if len(matches) == 1:
                    matched = matches[0]
                elif len(matches) > 1:
                    raise ValueError(f"Multiple published targets match external_id '{raw_ext}'")
                else:
                    raise ValueError(f"No published target matches external_id '{raw_ext}'")
            else:
                raise ValueError("Row must identify a post via post_url, external_id, or target_id")

            assert matched.published_at is not None
            published_at = _aware(matched.published_at)

            raw_ts = extracted.get("captured_at", "").strip()
            captured_at = (
                _parse_datetime(raw_ts, timezone) if ("captured_at" in reverse_map and raw_ts) else now
            )
            if captured_at > now + metrics_service.FUTURE_SLACK:
                raise ValueError("Reading time cannot be in the future")
            if captured_at < published_at:
                raise ValueError("Reading time is before the post was published")

            window_kind = metrics_service.window_for(published_at, captured_at)

            nums: dict[str, int | None] = {}
            for field in metrics_service.FIELDS:
                nums[field] = _parse_int_metric(extracted.get(field), field) if field in reverse_map else None
            if all(v is None for v in nums.values()):
                raise ValueError("Row has no numeric metrics")

            dedup_key: tuple[Any, ...] = (
                ("w", matched.id, window_kind) if window_kind != "custom" else ("t", matched.id, captured_at)
            )
            existing_id = (
                existing_by_window.get((matched.id, window_kind))
                if window_kind != "custom"
                else existing_by_ts.get((matched.id, captured_at))
            )
            if existing_id is not None or dedup_key in seen_keys:
                row_status = "overwrite"
            else:
                row_status = "create"
                seen_keys.add(dedup_key)

            values_out: dict[str, Any] = {
                "target_id": str(matched.id),
                "post_url": matched.post_url,
                "window_kind": window_kind,
                "captured_at": captured_at.isoformat(),
                **nums,
            }
            evaluated.append(
                _EvaluatedPostRow(
                    row_number=row_number,
                    status=row_status,
                    values=values_out,
                    existing_id=existing_id,
                    target_label=f"{matched.variant.platform_code}:{matched.post_url or matched.external_id}",
                    target_id=matched.id,
                    window_kind=window_kind,
                    captured_at=captured_at,
                    metrics=nums,
                )
            )
        except ValueError as error:
            evaluated.append(
                _EvaluatedPostRow(
                    row_number=row_number,
                    status="error",
                    values=dict(extracted),
                    error=str(error),
                )
            )
    return evaluated


# --- public service operations -------------------------------------------------------------------


def upload_csv(
    session: Session,
    actor: Actor,
    stream: BinaryIO,
    *,
    data_dir: Path,
    file_name: str | None,
    kind: str | None = None,
    account_id: uuid.UUID | None = None,
    platform_code: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """Step 1: validate, detect encoding/delimiter, guess mapping, stage file, and create batch."""
    if kind is not None and kind not in IMPORT_KINDS:
        raise ApiError(422, "INVALID_IMPORT_KIND", f"Unknown import kind '{kind}'")
    if platform_code is not None and get_platform(platform_code) is None:
        raise ApiError(422, "UNKNOWN_PLATFORM", f"Unknown platform '{platform_code}'")
    if account_id is not None:
        acct = account_service.get_account(session, actor, account_id)
        if platform_code is not None and acct.platform_code != platform_code:
            raise ApiError(422, "ACCOUNT_PLATFORM_MISMATCH", "Account does not belong to that platform")

    raw = _read_bounded(stream, MAX_CSV_BYTES)
    parsed = parse_csv_bytes(raw)
    guessed_kind, guessed_mapping = guess_kind_and_mapping(parsed.headers, preferred_kind=kind)
    safe_name = _safe_filename(file_name)

    batch_id = new_id()
    staged = _staged_path(data_dir, batch_id)
    _write_staged(staged, raw)
    try:
        batch = MetricImport(
            id=batch_id,
            owner_id=actor.user_id,
            kind=guessed_kind,
            file_name=safe_name,
            platform_code=platform_code,
            account_id=account_id,
            mapping=guessed_mapping,
            rows_total=len(parsed.rows),
            rows_created=0,
            rows_updated=0,
            status="pending",
            error=None,
        )
        session.add(batch)
        session.flush()
        audit.record(
            session,
            actor,
            "import.uploaded",
            target_type="metric_import",
            target_id=batch.id,
            ip=ip,
            kind=guessed_kind,
            file_name=safe_name,
            rows_total=len(parsed.rows),
            encoding=parsed.encoding,
        )
    except BaseException:
        staged.unlink(missing_ok=True)
        raise

    return {
        "import_id": batch.id,
        "file_name": safe_name,
        "status": batch.status,
        "encoding": parsed.encoding,
        "delimiter": parsed.delimiter,
        "headers": parsed.headers,
        "guessed_kind": guessed_kind,
        "guessed_mapping": guessed_mapping,
        "rows_total": len(parsed.rows),
        "sample_rows": [row for _, row in parsed.rows[:SAMPLE_LIMIT]],
    }


def preview_import(
    session: Session,
    actor: Actor,
    import_id: uuid.UUID,
    *,
    kind: str,
    mapping: Mapping[str, str],
    account_id: uuid.UUID | None = None,
    has_account_id: bool = False,
    platform_code: str | None = None,
    has_platform_code: bool = False,
    data_dir: Path,
    timezone: str = "Asia/Shanghai",
) -> dict[str, Any]:
    """Step 2: parse all rows with confirmed mapping, flag create/overwrite/error, update status."""
    batch = get_owned(session, MetricImport, import_id, MetricImport.owner_id, actor, what="Metric import")
    if batch.status not in ("pending", "previewed"):
        raise ApiError(
            409,
            "INVALID_STATE",
            f"Import batch is {batch.status} and can no longer be previewed",
            {"status": batch.status},
        )
    if kind not in IMPORT_KINDS:
        raise ApiError(422, "INVALID_IMPORT_KIND", f"Unknown import kind '{kind}'")

    # Inherit Step 1's account_id / platform_code when omitted in Step 2; explicit null clears them.
    effective_account_id = account_id if (has_account_id or account_id is not None) else batch.account_id
    effective_platform_code = (
        platform_code if (has_platform_code or platform_code is not None) else batch.platform_code
    )

    if effective_platform_code is not None and get_platform(effective_platform_code) is None:
        raise ApiError(422, "UNKNOWN_PLATFORM", f"Unknown platform '{effective_platform_code}'")

    default_account: Account | None = None
    if effective_account_id is not None:
        default_account = account_service.get_account(session, actor, effective_account_id)
        if effective_platform_code is not None and default_account.platform_code != effective_platform_code:
            raise ApiError(422, "ACCOUNT_PLATFORM_MISMATCH", "Account does not belong to that platform")

    staged = _staged_path(data_dir, batch.id)
    if not staged.is_file():
        raise ApiError(409, "IMPORT_FILE_MISSING", "Staged CSV file is no longer available; upload again")

    parsed = parse_csv_bytes(staged.read_bytes())
    clean_mapping = _validate_mapping(kind, mapping, parsed.headers)

    evaluated: list[_EvaluatedAccountRow] | list[_EvaluatedPostRow]
    if kind == "account_snapshots":
        evaluated = _evaluate_account_rows(
            session,
            actor,
            parsed,
            clean_mapping,
            default_account=default_account,
            platform_code=effective_platform_code,
            timezone=timezone,
        )
    else:
        evaluated = _evaluate_post_rows(
            session,
            actor,
            parsed,
            clean_mapping,
            default_account=default_account,
            platform_code=effective_platform_code,
            timezone=timezone,
        )

    create_count = sum(1 for r in evaluated if r.status == "create")
    overwrite_count = sum(1 for r in evaluated if r.status == "overwrite")
    error_count = sum(1 for r in evaluated if r.status == "error")

    batch.kind = kind
    batch.mapping = clean_mapping
    batch.account_id = effective_account_id
    batch.platform_code = effective_platform_code
    batch.rows_total = len(evaluated)
    batch.status = "previewed"
    batch.error = None
    session.flush()

    return {
        "import_id": batch.id,
        "kind": batch.kind,
        "status": batch.status,
        "encoding": parsed.encoding,
        "delimiter": parsed.delimiter,
        "mapping": clean_mapping,
        "rows_total": len(evaluated),
        "valid_count": create_count + overwrite_count,
        "create_count": create_count,
        "overwrite_count": overwrite_count,
        "error_count": error_count,
        "preview_rows": [
            {
                "row_number": r.row_number,
                "status": r.status,
                "values": r.values,
                "error": r.error,
                "existing_id": r.existing_id,
                "target_label": r.target_label,
            }
            for r in evaluated[:PREVIEW_LIMIT]
        ],
    }


def commit_import(
    session: Session,
    actor: Actor,
    import_id: uuid.UUID,
    *,
    skip_errors: bool = True,
    data_dir: Path,
    timezone: str = "Asia/Shanghai",
    ip: str | None = None,
) -> tuple[MetricImport, int, Path]:
    """Step 3: execute batch write inside DB tx; returns ``(batch, rows_skipped, staged_path)``.

    Caller commits the session FIRST, then removes ``staged_path`` so a failed commit never loses
    the uploaded CSV.

    **CRITICAL rollback rule (docs/04 §5)**:
    - Newly created rows get ``import_id = batch.id``.
    - Overwritten pre-existing rows update metric columns WITHOUT changing their existing
      ``import_id``, so rollback deletes only newly created rows and keeps overwritten rows intact.
    """
    batch = get_owned(session, MetricImport, import_id, MetricImport.owner_id, actor, what="Metric import")
    if batch.status == "pending":
        raise ApiError(409, "IMPORT_NOT_PREVIEWED", "Preview the import mapping before committing")
    if batch.status != "previewed":
        raise ApiError(
            409,
            "INVALID_STATE",
            f"Import batch is {batch.status} and cannot be committed",
            {"status": batch.status},
        )

    staged = _staged_path(data_dir, batch.id)
    if not staged.is_file():
        raise ApiError(409, "IMPORT_FILE_MISSING", "Staged CSV file is no longer available; upload again")

    parsed = parse_csv_bytes(staged.read_bytes())
    clean_mapping = _validate_mapping(batch.kind, batch.mapping, parsed.headers)
    default_account = (
        account_service.get_account(session, actor, batch.account_id)
        if batch.account_id is not None
        else None
    )

    now = utcnow()
    rows_created = 0
    rows_updated = 0
    rows_skipped = 0

    if batch.kind == "account_snapshots":
        evaluated_acct = _evaluate_account_rows(
            session,
            actor,
            parsed,
            clean_mapping,
            default_account=default_account,
            platform_code=batch.platform_code,
            timezone=timezone,
        )
        errors = [r for r in evaluated_acct if r.status == "error"]
        valid_acct = [r for r in evaluated_acct if r.status != "error"]
        if errors and not skip_errors:
            raise ApiError(
                422,
                "IMPORT_HAS_ERRORS",
                f"{len(errors)} row(s) failed validation; fix them or set skip_errors=true",
                {"error_count": len(errors)},
            )
        if not valid_acct:
            raise ApiError(422, "IMPORT_NO_VALID_ROWS", "No valid rows to import")
        rows_skipped = len(errors)

        # Deduplicate in-batch keys (last valid row wins) so PG ON CONFLICT never touches a row twice.
        deduped_acct: dict[tuple[uuid.UUID, date], _EvaluatedAccountRow] = {}
        for row in valid_acct:
            assert row.account_id is not None and row.captured_on is not None
            deduped_acct[(row.account_id, row.captured_on)] = row

        acct_ids = list({aid for aid, _ in deduped_acct})
        existing_keys = set(
            session.execute(
                select(AccountSnapshot.account_id, AccountSnapshot.captured_on).where(
                    AccountSnapshot.account_id.in_(acct_ids),
                    AccountSnapshot.source == "import",
                )
            ).all()
        )

        upsert_rows: list[dict[str, Any]] = []
        for key, row in deduped_acct.items():
            assert row.account_id is not None and row.captured_on is not None and row.metrics is not None
            if key in existing_keys:
                rows_updated += 1
            else:
                rows_created += 1
            upsert_rows.append(
                {
                    "id": new_id(),
                    "account_id": row.account_id,
                    "captured_on": row.captured_on,
                    **row.metrics,
                    "source": "import",
                    "raw": {"csv_row": row.row_number, "import_file": batch.file_name},
                    # Applied on INSERT ONLY; deliberately omitted from update_cols below!
                    "import_id": batch.id,
                    "created_by": actor.user_id,
                    "created_at": now,
                }
            )

        for offset in range(0, len(upsert_rows), UPSERT_BATCH_SIZE):
            ops.upsert(
                session,
                AccountSnapshot,
                upsert_rows[offset : offset + UPSERT_BATCH_SIZE],
                conflict_cols=["account_id", "captured_on", "source"],
                update_cols=[*ACCOUNT_METRIC_FIELDS, "raw"],
            )
        rows_total = len(evaluated_acct)
    else:
        evaluated_post = _evaluate_post_rows(
            session,
            actor,
            parsed,
            clean_mapping,
            default_account=default_account,
            platform_code=batch.platform_code,
            timezone=timezone,
        )
        errors_p = [r for r in evaluated_post if r.status == "error"]
        valid_post = [r for r in evaluated_post if r.status != "error"]
        if errors_p and not skip_errors:
            raise ApiError(
                422,
                "IMPORT_HAS_ERRORS",
                f"{len(errors_p)} row(s) failed validation; fix them or set skip_errors=true",
                {"error_count": len(errors_p)},
            )
        if not valid_post:
            raise ApiError(422, "IMPORT_NO_VALID_ROWS", "No valid rows to import")
        rows_skipped = len(errors_p)

        deduped_post: dict[tuple[Any, ...], _EvaluatedPostRow] = {}
        for post_row in valid_post:
            assert post_row.target_id is not None and post_row.window_kind is not None
            assert post_row.captured_at is not None
            key_p: tuple[Any, ...] = (
                ("w", post_row.target_id, post_row.window_kind)
                if post_row.window_kind != "custom"
                else ("t", post_row.target_id, post_row.captured_at)
            )
            deduped_post[key_p] = post_row

        target_id_set = {r.target_id for r in deduped_post.values() if r.target_id is not None}
        existing_snaps = list(
            session.scalars(
                select(PostMetricSnapshot)
                .join(PublishTarget, PublishTarget.id == PostMetricSnapshot.target_id)
                .join(PublishJob, PublishJob.id == PublishTarget.job_id)
                .where(
                    PublishJob.created_by == actor.user_id,
                    PostMetricSnapshot.source == "import",
                )
                .order_by(PostMetricSnapshot.created_at.desc(), PostMetricSnapshot.id.desc())
            )
        )
        existing_by_window: dict[tuple[uuid.UUID, str], PostMetricSnapshot] = {}
        existing_by_ts: dict[tuple[uuid.UUID, datetime], PostMetricSnapshot] = {}
        for snap in existing_snaps:
            if snap.target_id not in target_id_set:
                continue
            if snap.window_kind != "custom":
                existing_by_window.setdefault((snap.target_id, snap.window_kind), snap)
            existing_by_ts.setdefault((snap.target_id, _aware(snap.captured_at)), snap)

        for post_row in deduped_post.values():
            assert (
                post_row.target_id is not None
                and post_row.window_kind is not None
                and post_row.captured_at is not None
                and post_row.metrics is not None
            )
            existing_snap = (
                existing_by_window.get((post_row.target_id, post_row.window_kind))
                if post_row.window_kind != "custom"
                else existing_by_ts.get((post_row.target_id, post_row.captured_at))
            )
            if existing_snap is not None:
                # Overwrite metric values WITHOUT modifying existing_snap.import_id (docs/04 §5).
                for field in metrics_service.FIELDS:
                    setattr(existing_snap, field, post_row.metrics[field])
                existing_snap.captured_at = post_row.captured_at
                existing_snap.raw = {"csv_row": post_row.row_number, "import_file": batch.file_name}
                rows_updated += 1
            else:
                new_snap = PostMetricSnapshot(
                    id=new_id(),
                    target_id=post_row.target_id,
                    window_kind=post_row.window_kind,
                    captured_at=post_row.captured_at,
                    **post_row.metrics,
                    source="import",
                    raw={"csv_row": post_row.row_number, "import_file": batch.file_name},
                    import_id=batch.id,
                    created_by=actor.user_id,
                    created_at=now,
                )
                session.add(new_snap)
                rows_created += 1
        rows_total = len(evaluated_post)

    batch.rows_total = rows_total
    batch.rows_created = rows_created
    batch.rows_updated = rows_updated
    batch.status = "committed"
    batch.committed_at = now
    batch.error = None
    session.flush()
    audit.record(
        session,
        actor,
        "import.committed",
        target_type="metric_import",
        target_id=batch.id,
        ip=ip,
        kind=batch.kind,
        rows_total=rows_total,
        rows_created=rows_created,
        rows_updated=rows_updated,
        rows_skipped=rows_skipped,
    )
    return batch, rows_skipped, staged


def rollback_import(
    session: Session,
    actor: Actor,
    import_id: uuid.UUID,
    *,
    data_dir: Path | None = None,
    ip: str | None = None,
) -> tuple[MetricImport, int]:
    """Delete ONLY rows newly created by this batch (``import_id == batch.id``); keep overwritten rows."""
    batch = get_owned(session, MetricImport, import_id, MetricImport.owner_id, actor, what="Metric import")
    if batch.status != "committed":
        raise ApiError(
            409,
            "INVALID_STATE",
            f"Only committed imports can be rolled back (current status: {batch.status})",
            {"status": batch.status},
        )

    if batch.kind == "account_snapshots":
        result = session.execute(delete(AccountSnapshot).where(AccountSnapshot.import_id == batch.id))
    else:
        result = session.execute(delete(PostMetricSnapshot).where(PostMetricSnapshot.import_id == batch.id))
    rows_deleted = int(getattr(result, "rowcount", 0) or 0)

    batch.status = "rolled_back"
    batch.rolled_back_at = utcnow()
    session.flush()
    audit.record(
        session,
        actor,
        "import.rolled_back",
        target_type="metric_import",
        target_id=batch.id,
        ip=ip,
        kind=batch.kind,
        rows_deleted=rows_deleted,
    )
    if data_dir is not None:
        _staged_path(data_dir, batch.id).unlink(missing_ok=True)
    return batch, rows_deleted


def list_imports(
    session: Session,
    actor: Actor,
    *,
    kind: str | None = None,
    status: str | None = None,
    account_id: uuid.UUID | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[MetricImport], int]:
    if kind is not None and kind not in IMPORT_KINDS:
        raise ApiError(422, "INVALID_IMPORT_KIND", f"Unknown import kind '{kind}'")
    if status is not None and status not in IMPORT_STATUSES:
        raise ApiError(422, "INVALID_STATUS", f"Unknown import status '{status}'")
    query = owned(select(MetricImport), MetricImport.owner_id, actor)
    if kind is not None:
        query = query.where(MetricImport.kind == kind)
    if status is not None:
        query = query.where(MetricImport.status == status)
    if account_id is not None:
        query = query.where(MetricImport.account_id == account_id)
    total = int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = session.scalars(
        query.order_by(MetricImport.created_at.desc(), MetricImport.id.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total


def get_import(session: Session, actor: Actor, import_id: uuid.UUID) -> MetricImport:
    batch = get_owned(session, MetricImport, import_id, MetricImport.owner_id, actor, what="Metric import")
    if batch is None:
        raise not_found("Metric import")
    return batch
