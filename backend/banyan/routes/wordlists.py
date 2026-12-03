"""The validation word lists (docs/05 §3, docs/09 §2): sensitive words and commercial markers."""

from fastapi import APIRouter, Request

from ..deps import Reader, ReadSession, Writer, WriteSession, client_ip
from ..schemas.contents import Wordlist, WordlistIn, WordlistOut
from ..services import wordlists

router = APIRouter(prefix="/wordlists", tags=["wordlists"])


@router.get("/{name}", response_model=WordlistOut)
def get_wordlist(name: Wordlist, actor: Reader, session: ReadSession) -> WordlistOut:
    return WordlistOut(name=name, terms=wordlists.get_terms(session, actor, name))


@router.put("/{name}", response_model=WordlistOut)
def replace_wordlist(
    name: Wordlist, body: WordlistIn, actor: Writer, request: Request, session: WriteSession
) -> WordlistOut:
    """Replace the whole list; terms are trimmed and de-duplicated ignoring case."""
    terms = wordlists.replace(session, actor, name, body.terms, ip=client_ip(request))
    session.commit()
    return WordlistOut(name=name, terms=terms)
