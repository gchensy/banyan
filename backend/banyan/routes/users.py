"""Administering users: list, create, approve / disable, change role (docs/09 §2)."""

import uuid

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import func, select

from .. import audit
from ..deps import Admin, ReadSession, WriteSession, client_ip
from ..models import User
from ..schemas.common import Page
from ..schemas.identity import UserCreateIn, UserOut, UserStatus, UserUpdateIn
from ..services import identity

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=Page[UserOut])
def list_users(
    actor: Admin,
    session: ReadSession,
    status_: UserStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> Page[UserOut]:
    query = select(User)
    if status_ is not None:
        query = query.where(User.status == status_)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(query.order_by(User.created_at).limit(limit).offset(offset)).all()
    return Page[UserOut](items=[UserOut.model_validate(r) for r in rows], total=total)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreateIn, actor: Admin, request: Request, session: WriteSession) -> User:
    user = identity.create_user(
        session,
        username=body.username,
        email=str(body.email),
        password=body.password,
        display_name=body.display_name,
        role=body.role,
    )
    audit.record(
        session,
        actor,
        "user.created",
        target_type="user",
        target_id=user.id,
        ip=client_ip(request),
        role=body.role,
    )
    session.commit()
    return user


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: uuid.UUID, body: UserUpdateIn, actor: Admin, request: Request, session: WriteSession
) -> User:
    user = identity.update_user(
        session,
        actor,
        user_id,
        role=body.role,
        status=body.status,
        display_name=body.display_name,
        ip=client_ip(request),
    )
    session.commit()
    return user
