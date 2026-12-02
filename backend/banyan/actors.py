"""Who is acting: a person in a browser session, or an API token (docs/08 §4.1).

Every permission rule is decided on an ``Actor`` inside ``services/``, never per entry point, so
REST, MCP and the worker can never disagree about what a token may do.
"""

import uuid
from dataclasses import dataclass, field
from typing import Literal

from .models import SCOPES

ROLE_SCOPES: dict[str, frozenset[str]] = {
    "admin": frozenset(SCOPES),
    "member": frozenset({"read", "write", "publish"}),
}

Via = Literal["ui", "api", "mcp", "system"]


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    role: str
    kind: Literal["human", "token"]
    scopes: frozenset[str] = field(default_factory=frozenset)
    token_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    allow_agent_submit: bool = False
    # Recorded as ``confirmed_via`` and in audit metadata.
    via: Via = "ui"

    @classmethod
    def human(cls, user_id: uuid.UUID, role: str, session_id: uuid.UUID | None = None) -> "Actor":
        return cls(user_id, role, "human", ROLE_SCOPES.get(role, frozenset()), session_id=session_id)

    @classmethod
    def token(
        cls,
        user_id: uuid.UUID,
        role: str,
        token_id: uuid.UUID,
        token_scopes: list[str],
        *,
        allow_agent_submit: bool,
        via: Via = "api",
    ) -> "Actor":
        # Effective permissions are the role's scopes intersected with the token's: a member's
        # token that says "admin" still cannot administer anything (docs/03 §8).
        scopes = ROLE_SCOPES.get(role, frozenset()) & frozenset(token_scopes)
        return cls(
            user_id, role, "token", scopes, token_id=token_id, allow_agent_submit=allow_agent_submit, via=via
        )

    @property
    def is_human(self) -> bool:
        return self.kind == "human"

    @property
    def is_admin(self) -> bool:
        return "admin" in self.scopes

    @property
    def audit_type(self) -> str:
        return "user" if self.is_human else "agent"

    @property
    def audit_id(self) -> uuid.UUID:
        return self.user_id if self.is_human else (self.token_id or self.user_id)

    def can(self, scope: str) -> bool:
        return scope in self.scopes
