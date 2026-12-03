"""The validation word lists: sensitive words and commercial markers (docs/05 §3).

Hits are hints only: validation reports where a term appears and never edits the text.
"""

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..actors import Actor
from ..errors import ApiError
from ..models import WORDLISTS, WordlistEntry
from .scope import owned

MAX_TERMS = 2000
MAX_TERM_LENGTH = 100


def _check_list(name: str) -> None:
    if name not in WORDLISTS:
        raise ApiError(404, "NOT_FOUND", f"Word lists are {', '.join(WORDLISTS)}")


def get_terms(session: Session, actor: Actor, name: str) -> list[str]:
    _check_list(name)
    query = owned(select(WordlistEntry).where(WordlistEntry.list == name), WordlistEntry.owner_id, actor)
    return [row.term for row in session.scalars(query.order_by(WordlistEntry.created_at, WordlistEntry.id))]


def terms_for(session: Session, actor: Actor) -> tuple[list[str], list[str]]:
    """Both lists for validation: (sensitive, commercial)."""
    rows = session.scalars(owned(select(WordlistEntry), WordlistEntry.owner_id, actor)).all()
    return [r.term for r in rows if r.list == "sensitive"], [r.term for r in rows if r.list == "commercial"]


def normalise(terms: list[str]) -> list[str]:
    """Trimmed, non-empty, de-duplicated ignoring case (matching ignores case too), order kept."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in terms:
        term = raw.strip()
        if not term or term.casefold() in seen:
            continue
        if len(term) > MAX_TERM_LENGTH:
            raise ApiError(
                422, "TERM_TOO_LONG", f"Terms are at most {MAX_TERM_LENGTH} characters", {"term": term[:20]}
            )
        seen.add(term.casefold())
        out.append(term)
    if len(out) > MAX_TERMS:
        raise ApiError(422, "TOO_MANY_TERMS", f"A list holds at most {MAX_TERMS} terms")
    return out


def replace(
    session: Session, actor: Actor, name: str, terms: list[str], *, ip: str | None = None
) -> list[str]:
    """Replace the whole list. Stored variants keep their last validation until they are next written
    or validated; the publish-time checks validate again anyway (docs/05 §7)."""
    _check_list(name)
    cleaned = normalise(terms)
    session.execute(
        delete(WordlistEntry).where(WordlistEntry.owner_id == actor.user_id, WordlistEntry.list == name)
    )
    session.add_all(WordlistEntry(owner_id=actor.user_id, list=name, term=term) for term in cleaned)
    try:
        session.flush()
    except IntegrityError as error:
        # Another save of the same list committed between our delete and insert (PostgreSQL).
        raise ApiError(
            409, "WORDLIST_CONFLICT", "The list was saved elsewhere at the same time; try again"
        ) from error
    audit.record(
        session, actor, "wordlist.replaced", target_type="wordlist", ip=ip, list=name, count=len(cleaned)
    )
    return cleaned
