import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import EmailStr, Field

from .common import Model

Role = Literal["admin", "member"]
UserStatus = Literal["pending", "active", "disabled"]
Scope = Literal["read", "write", "publish", "admin"]
ActorType = Literal["user", "agent", "system"]
Password = Field(min_length=10, max_length=128)


class UserOut(Model):
    id: uuid.UUID
    username: str
    email: str
    display_name: str
    role: Role
    status: UserStatus
    created_at: datetime


class ActorOut(Model):
    kind: Literal["human", "token"]
    scopes: list[Scope]
    via: str


class MeOut(Model):
    user: UserOut
    actor: ActorOut


class SetupStateOut(Model):
    needed: bool
    signup_mode: Literal["approval", "open", "closed"]
    # The desktop app's window: signed in by the shell, so the UI offers no sign-out (docs/13 §4.1).
    desktop: bool


class SetupIn(Model):
    code: str = Field(min_length=1, max_length=64)
    username: str
    email: EmailStr
    display_name: str = Field(default="", max_length=120)
    password: str = Password


class LoginIn(Model):
    login: str = Field(min_length=1, max_length=320, description="Username or email")
    password: str = Field(min_length=1, max_length=128)


class SignupIn(Model):
    username: str
    email: EmailStr
    display_name: str = Field(default="", max_length=120)
    password: str = Password


class SignupOut(Model):
    user: UserOut
    requires_approval: bool


class PasswordChangeIn(Model):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Password


class UserCreateIn(Model):
    username: str
    email: EmailStr
    display_name: str = Field(default="", max_length=120)
    password: str = Password
    role: Role = "member"


class UserUpdateIn(Model):
    role: Role | None = None
    status: UserStatus | None = None
    display_name: str | None = Field(default=None, max_length=120)


class TokenOut(Model):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    scopes: list[Scope]
    allow_agent_submit: bool
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class TokenCreateIn(Model):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[Scope] = Field(min_length=1)
    expires_at: datetime | None = None
    allow_agent_submit: bool = False


class TokenCreatedOut(Model):
    token: TokenOut
    secret: str = Field(description="Shown once; only its hash is stored")


class TokenUpdateIn(Model):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    allow_agent_submit: bool | None = None


class AuditLogOut(Model):
    id: uuid.UUID
    actor_type: ActorType
    actor_id: uuid.UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    meta: dict[str, Any]
    ip: str | None
    created_at: datetime
