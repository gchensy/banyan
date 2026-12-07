"""Per-user isolation in one layer (docs/03 §8).

Every query over user-owned rows goes through ``owned``; nothing writes ``where owner_id = ...`` by
hand. When teams arrive (``workspace_id``), only this module changes.
"""

import uuid
from typing import Any, TypeVar

from sqlalchemy import Select
from sqlalchemy.orm import InstrumentedAttribute, Session

from ..actors import Actor
from ..errors import not_found

S = TypeVar("S", bound=Select[*tuple[Any, ...]])
M = TypeVar("M")


OwnerColumn = InstrumentedAttribute[uuid.UUID] | InstrumentedAttribute[uuid.UUID | None]


def owned(stmt: S, owner_column: OwnerColumn, actor: Actor) -> S:
    """Restrict a select to rows the actor owns."""
    return stmt.where(owner_column == actor.user_id)


def get_owned(
    session: Session,
    model: type[M],
    row_id: uuid.UUID,
    owner_column: OwnerColumn,
    actor: Actor,
    *,
    what: str = "Resource",
    admin_sees_all: bool = False,
) -> M:
    """Load one row the actor owns. Someone else's row is reported as missing, not forbidden, so
    ids of other people's data leak nothing."""
    row = session.get(model, row_id)
    if row is None:
        raise not_found(what)
    if getattr(row, owner_column.key) != actor.user_id and not (admin_sees_all and actor.is_admin):
        raise not_found(what)
    return row
