"""The ideas board and the benchmark library (docs/09 §2)."""

import uuid

from fastapi import APIRouter, Query, Request, status

from ..deps import Reader, ReadSession, Writer, WriteSession, client_ip
from ..models import Bookmark, Idea
from ..schemas.analytics import Window
from ..schemas.common import Page
from ..schemas.contents import ContentOut
from ..schemas.ideas import (
    BookmarkIn,
    BookmarkOut,
    BookmarkStatus,
    BookmarkUpdateIn,
    IdeaIn,
    IdeaOut,
    IdeaStatus,
    IdeaUpdateIn,
    ToContentIn,
    TopicSuggestIn,
    TopicSuggestOut,
)
from ..schemas.topic_context import TopicContextOut
from ..services import ideas, topic_context, topic_suggestions
from .contents import content_out

ideas_router = APIRouter(prefix="/ideas", tags=["ideas"])
bookmarks_router = APIRouter(prefix="/bookmarks", tags=["bookmarks"])


# --- ideas ---------------------------------------------------------------------------------------


@ideas_router.get("", response_model=Page[IdeaOut])
def list_ideas(
    actor: Reader,
    session: ReadSession,
    status_: IdeaStatus | None = Query(default=None, alias="status"),
    topic: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[IdeaOut]:
    rows, total = ideas.list_ideas(
        session, actor, ideas.IdeaFilter(status=status_, topic=topic, q=q, limit=limit, offset=offset)
    )
    return Page[IdeaOut](items=[IdeaOut.model_validate(r) for r in rows], total=total)


@ideas_router.post("", response_model=IdeaOut, status_code=status.HTTP_201_CREATED)
def create_idea(body: IdeaIn, actor: Writer, request: Request, session: WriteSession) -> Idea:
    idea = ideas.create_idea(session, actor, **body.model_dump(), ip=client_ip(request))
    session.commit()
    return idea


@ideas_router.get("/topic-context", response_model=TopicContextOut)
def get_topic_context(
    actor: Reader,
    session: ReadSession,
    window: Window = Query(
        default="d7", description="Preferred metric snapshot window (falls back to latest)"
    ),
    days: int = Query(default=90, ge=1, le=365, description="Lookback window in days for top/bottom posts"),
    ideas_limit: int = Query(default=30, ge=1, le=100, description="Maximum recent open ideas to include"),
    bookmarks_limit: int = Query(default=20, ge=1, le=50, description="Maximum recent bookmarks to include"),
    topics_limit: int = Query(
        default=10, ge=1, le=30, description="Maximum high-performing topics to include"
    ),
) -> TopicContextOut:
    """Read-only context bundle for agent topic ideation (docs/06 §5, docs/08 §3.2, docs/09 §2)."""
    result = topic_context.get_topic_context(
        session,
        actor,
        window=window,
        days=days,
        ideas_limit=ideas_limit,
        bookmarks_limit=bookmarks_limit,
        topics_limit=topics_limit,
    )
    return TopicContextOut.model_validate(result)


@ideas_router.post("/suggest", response_model=TopicSuggestOut)
def suggest_topics(
    actor: Writer,
    request: Request,
    session: WriteSession,
    body: TopicSuggestIn | None = None,
) -> TopicSuggestOut:
    """Rule-based topic suggestions written to the ideas inbox (docs/06 §5, docs/09 §2)."""
    params = body or TopicSuggestIn()
    result = topic_suggestions.suggest_topics(
        session,
        actor,
        limit=params.limit,
        lookback_days=params.lookback_days,
        window=params.window,
        dry_run=params.dry_run,
        ip=client_ip(request),
    )
    if not params.dry_run:
        session.commit()
    return TopicSuggestOut.model_validate(result)


@ideas_router.get("/{idea_id}", response_model=IdeaOut)
def get_idea(idea_id: uuid.UUID, actor: Reader, session: ReadSession) -> Idea:
    return ideas.get_idea(session, actor, idea_id)


@ideas_router.patch("/{idea_id}", response_model=IdeaOut)
def update_idea(
    idea_id: uuid.UUID, body: IdeaUpdateIn, actor: Writer, request: Request, session: WriteSession
) -> Idea:
    idea = ideas.update_idea(
        session, actor, idea_id, body.model_dump(exclude_unset=True), ip=client_ip(request)
    )
    session.commit()
    return idea


@ideas_router.delete("/{idea_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_idea(idea_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> None:
    ideas.delete_idea(session, actor, idea_id, ip=client_ip(request))
    session.commit()


@ideas_router.post("/{idea_id}/to-content", response_model=ContentOut, status_code=status.HTTP_201_CREATED)
def idea_to_content(
    idea_id: uuid.UUID, body: ToContentIn, actor: Writer, request: Request, session: WriteSession
) -> ContentOut:
    """A draft content from the idea (title, note → body, topics) with an empty variant per platform;
    the idea moves to ``writing``."""
    content = ideas.idea_to_content(
        session,
        actor,
        idea_id,
        content_type=body.content_type,
        platforms=body.platforms,
        ip=client_ip(request),
    )
    session.commit()
    return content_out(content)


# --- bookmarks -----------------------------------------------------------------------------------


@bookmarks_router.get("", response_model=Page[BookmarkOut])
def list_bookmarks(
    actor: Reader,
    session: ReadSession,
    status_: BookmarkStatus | None = Query(default=None, alias="status"),
    platform: str | None = None,
    topic: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[BookmarkOut]:
    flt = ideas.BookmarkFilter(
        status=status_, platform=platform, topic=topic, q=q, limit=limit, offset=offset
    )
    rows, total = ideas.list_bookmarks(session, actor, flt)
    return Page[BookmarkOut](items=[BookmarkOut.model_validate(r) for r in rows], total=total)


@bookmarks_router.post("", response_model=BookmarkOut, status_code=status.HTTP_201_CREATED)
def create_bookmark(body: BookmarkIn, actor: Writer, request: Request, session: WriteSession) -> Bookmark:
    data = body.model_dump()
    bookmark = ideas.create_bookmark(session, actor, **data, ip=client_ip(request))
    session.commit()
    return bookmark


@bookmarks_router.get("/{bookmark_id}", response_model=BookmarkOut)
def get_bookmark(bookmark_id: uuid.UUID, actor: Reader, session: ReadSession) -> Bookmark:
    return ideas.get_bookmark(session, actor, bookmark_id)


@bookmarks_router.patch("/{bookmark_id}", response_model=BookmarkOut)
def update_bookmark(
    bookmark_id: uuid.UUID, body: BookmarkUpdateIn, actor: Writer, request: Request, session: WriteSession
) -> Bookmark:
    """Filling in hook / structure / takeaway moves an ``inbox`` bookmark to ``analyzed``."""
    bookmark = ideas.update_bookmark(
        session, actor, bookmark_id, body.model_dump(exclude_unset=True), ip=client_ip(request)
    )
    session.commit()
    return bookmark


@bookmarks_router.delete("/{bookmark_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bookmark(bookmark_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> None:
    ideas.delete_bookmark(session, actor, bookmark_id, ip=client_ip(request))
    session.commit()


@bookmarks_router.post("/{bookmark_id}/to-idea", response_model=IdeaOut, status_code=status.HTTP_201_CREATED)
def bookmark_to_idea(bookmark_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession) -> Idea:
    idea = ideas.bookmark_to_idea(session, actor, bookmark_id, ip=client_ip(request))
    session.commit()
    return idea
