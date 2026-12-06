"""The ideas board and the benchmark library (docs/07 §7–§8).

An idea's status order (inbox → researching → scheduled → writing → done, or dropped) is the usual
path, not a rule: people move cards freely, "turn into content" jumps straight to ``writing``, and
the first successful publish of a content written from an idea marks the idea ``done``.
A bookmark keeps an excerpt and a takeaway, never the full post.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..db.search import contains_text, full_text_search, json_array_contains
from ..errors import ApiError
from ..models import BOOKMARK_STATUSES, IDEA_STATUSES, Bookmark, Content, Idea
from ..platforms.registry import get_platform
from ..platforms.rules import clean_tags
from . import contents
from .scope import get_owned, owned

MAX_TOPICS = 20
MAX_EXCERPT = 2000  # an excerpt, not a copy of the post (docs/07 §8)
METRIC_FIELDS = ("views", "likes", "comments", "shares", "saves")
ANALYSIS_FIELDS = ("hook", "structure", "takeaway")
OTHER_PLATFORM = "other"


def _topics(values: Sequence[str]) -> list[str]:
    topics = clean_tags(values)
    if len(topics) > MAX_TOPICS:
        raise ApiError(422, "TOO_MANY_TOPICS", f"At most {MAX_TOPICS} topics")
    return topics


def _url(value: str | None, *, required: bool = False) -> str | None:
    url = (value or "").strip()
    if not url:
        if required:
            raise ApiError(422, "INVALID_URL", "Paste the link (http or https)")
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > 1000:
        raise ApiError(422, "INVALID_URL", "Paste the link (http or https)")
    return url


def _score(value: Any) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
        raise ApiError(422, "INVALID_SCORE", "A score is 0–100")
    return value


def _status(value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ApiError(422, "INVALID_STATUS", f"Status is one of {', '.join(allowed)}")
    return value


# --- ideas ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class IdeaFilter:
    status: str | None = None
    topic: str | None = None
    q: str | None = None
    limit: int = 100
    offset: int = 0


def list_ideas(session: Session, actor: Actor, flt: IdeaFilter) -> tuple[list[Idea], int]:
    query = owned(select(Idea), Idea.owner_id, actor)
    if flt.status is not None:
        query = query.where(Idea.status == flt.status)
    topic = clean_tags([flt.topic or ""])
    if topic:
        query = query.where(json_array_contains(session, Idea.topics, topic[0]))
    if flt.q:
        query = query.where(or_(contains_text(Idea.title, flt.q), contains_text(Idea.note, flt.q)))
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        # Scored ideas first, best first; then the newest.
        query.order_by(Idea.score.is_(None), Idea.score.desc(), Idea.created_at.desc(), Idea.id.desc())
        .limit(flt.limit)
        .offset(flt.offset)
    ).all()
    return list(rows), total


def get_idea(session: Session, actor: Actor, idea_id: uuid.UUID) -> Idea:
    return get_owned(session, Idea, idea_id, Idea.owner_id, actor, what="Idea")


def create_idea(
    session: Session,
    actor: Actor,
    *,
    title: str,
    note: str = "",
    topics: Sequence[str] = (),
    score: int | None = None,
    source_url: str | None = None,
    scheduled_for: date | None = None,
    status: str = "inbox",
    ip: str | None = None,
) -> Idea:
    if not title.strip():
        raise ApiError(422, "EMPTY_TITLE", "An idea needs a title")
    idea = Idea(
        owner_id=actor.user_id,
        title=title.strip()[:200],
        note=note,
        topics=_topics(topics),
        score=_score(score),
        source_url=_url(source_url),
        scheduled_for=scheduled_for,
        status=_status(status, IDEA_STATUSES),
    )
    session.add(idea)
    session.flush()
    audit.record(session, actor, "idea.created", target_type="idea", target_id=idea.id, ip=ip)
    return idea


def update_idea(
    session: Session, actor: Actor, idea_id: uuid.UUID, changes: dict[str, Any], *, ip: str | None = None
) -> Idea:
    idea = get_idea(session, actor, idea_id)
    applied: list[str] = []
    if changes.get("title") is not None:
        if not str(changes["title"]).strip():
            raise ApiError(422, "EMPTY_TITLE", "An idea needs a title")
        idea.title = str(changes["title"]).strip()[:200]
        applied.append("title")
    if changes.get("note") is not None:
        idea.note = str(changes["note"])
        applied.append("note")
    if changes.get("topics") is not None:
        idea.topics = _topics(changes["topics"])
        applied.append("topics")
    if "score" in changes:
        idea.score = _score(changes["score"])
        applied.append("score")
    if "source_url" in changes:
        idea.source_url = _url(changes["source_url"])
        applied.append("source_url")
    if "scheduled_for" in changes:
        idea.scheduled_for = changes["scheduled_for"]
        applied.append("scheduled_for")
    if changes.get("status") is not None and changes["status"] != idea.status:
        idea.status = _status(changes["status"], IDEA_STATUSES)
        applied.append("status")
    if applied:
        audit.record(
            session, actor, "idea.updated", target_type="idea", target_id=idea.id, ip=ip, fields=applied
        )
    return idea


def delete_idea(session: Session, actor: Actor, idea_id: uuid.UUID, *, ip: str | None = None) -> None:
    """Deleting an idea keeps what came from it: contents and bookmarks just lose the link."""
    idea = get_idea(session, actor, idea_id)
    session.execute(update(Content).where(Content.idea_id == idea.id).values(idea_id=None))
    session.execute(update(Bookmark).where(Bookmark.idea_id == idea.id).values(idea_id=None))
    session.delete(idea)
    audit.record(session, actor, "idea.deleted", target_type="idea", target_id=idea.id, ip=ip)


def idea_to_content(
    session: Session,
    actor: Actor,
    idea_id: uuid.UUID,
    *,
    content_type: str,
    platforms: Sequence[str] = (),
    ip: str | None = None,
) -> Content:
    """docs/07 §7: title, note and topics become a draft content with empty variants; the idea moves
    to ``writing`` from whatever status it was in."""
    idea = get_idea(session, actor, idea_id)
    content = contents.create_content(
        session,
        actor,
        content_type=content_type,
        title=idea.title,
        body_md=idea.note,
        topics=idea.topics,
        platforms=platforms,
        idea_id=idea.id,
        ip=ip,
    )
    if idea.status != "writing":
        idea.status = "writing"
    audit.record(
        session,
        actor,
        "idea.to_content",
        target_type="idea",
        target_id=idea.id,
        ip=ip,
        content_id=str(content.id),
    )
    return content


def mark_done_for(session: Session, content: Content) -> None:
    """Called on a content's first successful publish: its idea is done (unless it was dropped)."""
    if content.idea_id is None:
        return
    idea = session.get(Idea, content.idea_id)
    if idea is not None and idea.status not in ("done", "dropped"):
        idea.status = "done"


# --- bookmarks -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class BookmarkFilter:
    status: str | None = None
    platform: str | None = None
    topic: str | None = None
    q: str | None = None
    limit: int = 20
    offset: int = 0


def _platform(code: str) -> str:
    code = code.strip()
    if code != OTHER_PLATFORM and get_platform(code) is None:
        raise ApiError(422, "UNKNOWN_PLATFORM", f"Unknown platform '{code}' (use '{OTHER_PLATFORM}')")
    return code


def _metrics(values: dict[str, Any] | None) -> dict[str, int]:
    """The numbers as seen when saved; only the five metric fields, only non-negative integers."""
    out: dict[str, int] = {}
    for name, value in (values or {}).items():
        if value is None:
            continue
        if name not in METRIC_FIELDS or not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ApiError(
                422, "INVALID_METRICS", f"metrics takes {', '.join(METRIC_FIELDS)} as whole numbers"
            )
        out[name] = value
    return out


def _excerpt(text: str) -> str:
    if len(text) > MAX_EXCERPT:
        raise ApiError(
            422,
            "EXCERPT_TOO_LONG",
            f"Keep an excerpt of at most {MAX_EXCERPT} characters, not the whole post",
        )
    return text


def list_bookmarks(session: Session, actor: Actor, flt: BookmarkFilter) -> tuple[list[Bookmark], int]:
    query = owned(select(Bookmark), Bookmark.owner_id, actor)
    if flt.status is not None:
        query = query.where(Bookmark.status == flt.status)
    if flt.platform is not None:
        query = query.where(Bookmark.platform_code == flt.platform)
    topic = clean_tags([flt.topic or ""])
    if topic:
        query = query.where(json_array_contains(session, Bookmark.topics, topic[0]))
    if flt.q:
        match = full_text_search(
            session,
            Bookmark.id,
            (
                Bookmark.title,
                Bookmark.excerpt,
                Bookmark.author,
                Bookmark.hook,
                Bookmark.structure,
                Bookmark.takeaway,
            ),
            flt.q,
            fts_table="bookmarks_fts",
        )
        if match is not None:
            query = query.where(match)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(Bookmark.created_at.desc(), Bookmark.id.desc()).limit(flt.limit).offset(flt.offset)
    ).all()
    return list(rows), total


def get_bookmark(session: Session, actor: Actor, bookmark_id: uuid.UUID) -> Bookmark:
    return get_owned(session, Bookmark, bookmark_id, Bookmark.owner_id, actor, what="Bookmark")


def create_bookmark(
    session: Session,
    actor: Actor,
    *,
    url: str,
    platform_code: str = OTHER_PLATFORM,
    author: str = "",
    title: str = "",
    excerpt: str = "",
    metrics: dict[str, Any] | None = None,
    hook: str = "",
    structure: str = "",
    takeaway: str = "",
    topics: Sequence[str] = (),
    ip: str | None = None,
) -> Bookmark:
    link = _url(url, required=True)
    existing = session.scalar(
        owned(select(Bookmark.id).where(Bookmark.url == link), Bookmark.owner_id, actor)
    )
    if existing is not None:
        raise ApiError(
            409, "BOOKMARK_EXISTS", "This link is already in the library", {"bookmark_id": str(existing)}
        )
    analysed = any(part.strip() for part in (hook, structure, takeaway))
    bookmark = Bookmark(
        owner_id=actor.user_id,
        platform_code=_platform(platform_code),
        url=link,
        author=author.strip()[:200],
        title=title.strip()[:300],
        excerpt=_excerpt(excerpt),
        metrics=_metrics(metrics),
        hook=hook,
        structure=structure,
        takeaway=takeaway,
        topics=_topics(topics),
        status="analyzed" if analysed else "inbox",
    )
    session.add(bookmark)
    try:
        session.flush()
    except IntegrityError as error:
        # The same link saved twice at once (a double click, an agent's retry): the unique index wins.
        raise ApiError(409, "BOOKMARK_EXISTS", "This link is already in the library") from error
    audit.record(session, actor, "bookmark.created", target_type="bookmark", target_id=bookmark.id, ip=ip)
    return bookmark


def update_bookmark(
    session: Session, actor: Actor, bookmark_id: uuid.UUID, changes: dict[str, Any], *, ip: str | None = None
) -> Bookmark:
    """Filling in the breakdown (hook / structure / takeaway) moves an ``inbox`` bookmark to
    ``analyzed`` for a person to look at — the same whether a person or an agent wrote it."""
    bookmark = get_bookmark(session, actor, bookmark_id)
    applied: list[str] = []
    for name in ("author", "title"):
        if changes.get(name) is not None:
            setattr(bookmark, name, str(changes[name]).strip()[: 200 if name == "author" else 300])
            applied.append(name)
    if changes.get("excerpt") is not None:
        bookmark.excerpt = _excerpt(str(changes["excerpt"]))
        applied.append("excerpt")
    if changes.get("platform_code") is not None:
        bookmark.platform_code = _platform(str(changes["platform_code"]))
        applied.append("platform_code")
    if "metrics" in changes:
        bookmark.metrics = _metrics(changes["metrics"])
        applied.append("metrics")
    if changes.get("topics") is not None:
        bookmark.topics = _topics(changes["topics"])
        applied.append("topics")
    for name in ANALYSIS_FIELDS:
        if changes.get(name) is not None:
            setattr(bookmark, name, str(changes[name]))
            applied.append(name)
    if changes.get("status") is not None:
        bookmark.status = _status(changes["status"], BOOKMARK_STATUSES)
        applied.append("status")
    elif bookmark.status == "inbox" and any(getattr(bookmark, name).strip() for name in ANALYSIS_FIELDS):
        bookmark.status = "analyzed"
        applied.append("status")
    if applied:
        audit.record(
            session,
            actor,
            "bookmark.updated",
            target_type="bookmark",
            target_id=bookmark.id,
            ip=ip,
            fields=applied,
        )
    return bookmark


def delete_bookmark(session: Session, actor: Actor, bookmark_id: uuid.UUID, *, ip: str | None = None) -> None:
    bookmark = get_bookmark(session, actor, bookmark_id)
    session.delete(bookmark)
    audit.record(session, actor, "bookmark.deleted", target_type="bookmark", target_id=bookmark.id, ip=ip)


def bookmark_to_idea(
    session: Session, actor: Actor, bookmark_id: uuid.UUID, *, ip: str | None = None
) -> Idea:
    """docs/07 §7: an idea carrying the bookmark's link and topics; the bookmark becomes ``adapted``.
    Asking again returns the idea it already became."""
    bookmark = get_bookmark(session, actor, bookmark_id)
    if bookmark.idea_id is not None:
        idea = session.get(Idea, bookmark.idea_id)
        if idea is not None:
            return idea
    lines = [
        f"{label}: {text.strip()}"
        for label, text in (
            ("Takeaway", bookmark.takeaway),
            ("Hook", bookmark.hook),
            ("Structure", bookmark.structure),
        )
        if text.strip()
    ]
    idea = create_idea(
        session,
        actor,
        title=bookmark.title or bookmark.takeaway.strip()[:200] or bookmark.url,
        note="\n".join(lines),
        topics=bookmark.topics,
        source_url=bookmark.url,
        ip=ip,
    )
    bookmark.idea_id = idea.id
    bookmark.status = "adapted"
    audit.record(
        session,
        actor,
        "bookmark.to_idea",
        target_type="bookmark",
        target_id=bookmark.id,
        ip=ip,
        idea_id=str(idea.id),
    )
    return idea
