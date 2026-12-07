"""SQLAlchemy ORM models. Portable types only (docs/03 §2); tables are added with their features."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .clock import utcnow
from .db.base import Base
from .ids import new_id

JOB_STATES = ("queued", "running", "done", "failed", "dead")
ROLES = ("admin", "member")
USER_STATUSES = ("pending", "active", "disabled")
SCOPES = ("read", "write", "publish", "admin")
ACTOR_TYPES = ("user", "agent", "system")
ACCOUNT_STATUSES = ("active", "expiring", "expired", "disabled")
CREDENTIAL_KINDS = ("api_token", "oauth")
CHANNEL_KINDS = ("manual", "extension", "mcp", "api")
HEALTH_STATUSES = ("ok", "degraded", "down", "unknown")
MATERIAL_KINDS = ("image", "video", "audio", "document", "template", "hook", "tagset", "note")
FILE_KINDS = ("image", "video", "audio", "document")
LICENSES = ("original", "licensed", "cc0", "unknown")
CONTENT_STATUSES = ("draft", "published", "archived")
CONTENT_TYPES = ("dynamic", "article", "video")
VARIANT_STATUSES = ("empty", "draft", "valid", "approved")
MEDIA_ROLES = ("cover", "inline", "video")
WORDLISTS = ("sensitive", "commercial")
PUBLISH_JOB_STATUSES = ("scheduled", "active", "done", "failed", "cancelled")
TARGET_STATES = (
    "pending",
    "validating",
    "filling",
    "ready",
    "awaiting_manual",
    "submitting",
    "unknown",
    "success",
    "failed",
    "cancelled",
)
CONFIRM_VIAS = ("ui", "api", "mcp")
WINDOW_KINDS = ("d1", "d7", "d30", "custom")
METRIC_SOURCES = ("api", "mcp", "import", "manual")
IMPORT_KINDS = ("account_snapshots", "post_metrics")
IMPORT_STATUSES = ("pending", "previewed", "committed", "failed", "rolled_back")
IDEA_STATUSES = ("inbox", "researching", "scheduled", "writing", "done", "dropped")
BOOKMARK_STATUSES = ("inbox", "analyzed", "adapted")
EXTENSION_TASK_STATES = ("queued", "claimed", "filled", "failed", "published", "cancelled")
WEBHOOK_EVENTS = (
    "publish.ready",
    "publish.success",
    "publish.failed",
    "publish.unknown",
    "account.expired",
    "metrics.collected",
    "report.generated",
)
WEBHOOK_TEST_EVENT = "webhook.test"
AGENT_RUN_STATUSES = ("ok", "error", "denied")

# The built-in manual channel (docs/03 §4.B): created by migration 0003, shared, never deleted.
MANUAL_CHANNEL_ID = uuid.UUID("00000000-0000-7000-8000-000000000001")

# Partial-index predicate for soft-deleted tables (docs/03 §2). Plain SQL that both dialects accept.
NOT_DELETED = text("deleted_at IS NULL")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Job(Base):
    """A unit of background work (docs/02 §6).

    ``failed``: the handler said retrying is pointless. ``dead``: attempts ran out, or the job was
    left running by a stopped process and may not be retried (``max_attempts = 1``, e.g. a submit).
    """

    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    run_after: Mapped[datetime] = mapped_column(default=utcnow)
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    last_error: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None]
    # Carries the attempt counter or time bucket, so a retry never collides with a finished job.
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    worker_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint(_in("state", JOB_STATES), name="state"),
        Index("ix_jobs_state_run_after", "state", "run_after"),
    )


class User(Base):
    """A person who signs in to Banyan (docs/03 §4.A). Never deleted, only disabled.

    ``username`` and ``email`` are stored lower-cased, so uniqueness is case-insensitive on both
    databases without dialect-specific collations.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16), default="member")
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="role"),
        CheckConstraint(_in("status", USER_STATUSES), name="status"),
    )


class UserSession(Base):
    """A signed-in browser. The cookie holds a random token; only its SHA-256 is stored."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    user_agent: Mapped[str | None] = mapped_column(String(255))

    user: Mapped[User] = relationship(lazy="joined")


class ApiToken(Base):
    """A bearer token for agents and scripts (docs/08 §3.1). Only the SHA-256 is stored."""

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]] = mapped_column(default=list)
    # Lets this token submit `ready` targets on low/medium-risk platforms (docs/08 §4). Off by
    # default and only a human session may turn it on.
    allow_agent_submit: Mapped[bool] = mapped_column(default=False)
    last_used_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    user: Mapped[User] = relationship(lazy="joined")


class AuditLog(Base):
    """Every state-changing action, kept forever (docs/03 §4.A, docs/11 §3).

    ``actor_id`` and ``target_id`` are polymorphic references, so there are deliberately no
    foreign keys: nothing deleted elsewhere can ever take audit rows with it.
    """

    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str | None] = mapped_column(String(64))
    target_id: Mapped[str | None] = mapped_column(String(64))
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("actor_type", ACTOR_TYPES), name="actor_type"),
        Index("ix_audit_logs_created_at", "created_at"),
        Index("ix_audit_logs_actor_id", "actor_id"),
        Index("ix_audit_logs_target", "target_type", "target_id"),
        Index("ix_audit_logs_action_created_at", "action", "created_at"),
        Index("ix_audit_logs_actor_type_created_at", "actor_type", "created_at"),
    )


class Account(Base):
    """An identity on one platform (docs/03 §4.B). Soft-deleted, because publish history points at it."""

    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    # Validated against the platform registry in code; no CHECK, so adding a platform needs no migration.
    platform_code: Mapped[str] = mapped_column(String(32))
    handle: Mapped[str | None] = mapped_column(String(120))
    display_name: Mapped[str] = mapped_column(String(120))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    profile_url: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), default="active")
    positioning: Mapped[str] = mapped_column(Text, default="")
    cadence: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(default=False)
    last_verified_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None]

    credentials: Mapped[list["AccountCredential"]] = relationship(
        lazy="selectin",
        order_by="AccountCredential.created_at.desc(), AccountCredential.id.desc()",
        viewonly=True,
    )

    @property
    def _active_credential(self) -> "AccountCredential | None":
        return self.credentials[0] if self.credentials else None

    @property
    def has_credentials(self) -> bool:
        return self._active_credential is not None

    @property
    def credential_kind(self) -> str | None:
        cred = self._active_credential
        return cred.kind if cred is not None else None

    @property
    def credential_meta(self) -> dict[str, Any] | None:
        cred = self._active_credential
        return dict(cred.meta) if cred is not None else None

    @property
    def credential_expires_at(self) -> datetime | None:
        cred = self._active_credential
        return cred.expires_at if cred is not None else None

    @property
    def credential_rotated_at(self) -> datetime | None:
        cred = self._active_credential
        return cred.rotated_at if cred is not None else None

    __table_args__ = (
        CheckConstraint(_in("status", ACCOUNT_STATUSES), name="status"),
        Index("ix_accounts_owner_id_created_at", "owner_id", "created_at"),
        Index(
            "uq_accounts_owner_platform_handle",
            "owner_id",
            "platform_code",
            "handle",
            unique=True,
            sqlite_where=NOT_DELETED,
            postgresql_where=NOT_DELETED,
        ),
        Index(
            "uq_accounts_owner_platform_default",
            "owner_id",
            "platform_code",
            unique=True,
            sqlite_where=text("is_default AND deleted_at IS NULL"),
            postgresql_where=text("is_default AND deleted_at IS NULL"),
        ),
    )


class AccountCredential(Base):
    """Fernet-encrypted credentials held by Banyan for an account (e.g. X API token, docs/03 §4.B).

    Physically deleted immediately when the owning account is soft-deleted (docs/11 §4), and
    cascades if the account row is ever physically removed.
    """

    __tablename__ = "account_credentials"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    secret_enc: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)
    expires_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    rotated_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint(_in("kind", CREDENTIAL_KINDS), name="kind"),
        Index("ix_account_credentials_account_id", "account_id"),
    )


class Channel(Base):
    """Something that publishes or collects for accounts (docs/02 §5, docs/03 §4.B)."""

    __tablename__ = "channels"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))
    is_shared: Mapped[bool] = mapped_column(default=False)
    config_public: Mapped[dict[str, Any]] = mapped_column(default=dict)
    config_enc: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=True)
    health_status: Mapped[str] = mapped_column(String(16), default="unknown")
    health_checked_at: Mapped[datetime | None]
    health_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint(_in("kind", CHANNEL_KINDS), name="kind"),
        CheckConstraint(_in("health_status", HEALTH_STATUSES), name="health_status"),
    )


class AccountChannel(Base):
    """An account served by a channel; ``remote_account_id`` is empty for the extension (no discovery)."""

    __tablename__ = "account_channels"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), index=True)
    channel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channels.id", ondelete="RESTRICT"))
    remote_account_id: Mapped[str | None] = mapped_column(String(200))
    capabilities: Mapped[list[str]] = mapped_column(default=list)
    is_default_publish: Mapped[bool] = mapped_column(default=False)
    is_default_collect: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    channel: Mapped[Channel] = relationship()

    __table_args__ = (UniqueConstraint("channel_id", "remote_account_id"),)


class Material(Base):
    """A file (image, video, audio, document) or a piece of reusable text (docs/07)."""

    __tablename__ = "materials"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    # Relative to BANYAN_DATA_DIR, e.g. "media/01/01a2…/orig.jpg".
    file_path: Mapped[str | None] = mapped_column(String(300))
    mime: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None]
    height: Mapped[int | None]
    duration_s: Mapped[int | None]
    sha256: Mapped[str | None] = mapped_column(String(64))
    tags: Mapped[list[str]] = mapped_column(default=list)
    license: Mapped[str] = mapped_column(String(16), default="unknown")
    license_expires_on: Mapped[date | None]
    source_url: Mapped[str | None] = mapped_column(String(500))
    # Derived crop provenance (docs/07 §3.1): source deletion clears the link and keeps the crop.
    source_material_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("materials.id", ondelete="SET NULL")
    )
    crop_meta: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    deleted_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint(_in("kind", MATERIAL_KINDS), name="kind"),
        CheckConstraint(_in("license", LICENSES), name="license"),
        Index("ix_materials_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_materials_source_material_id", "source_material_id"),
        Index(
            "uq_materials_owner_sha256",
            "owner_id",
            "sha256",
            unique=True,
            sqlite_where=NOT_DELETED,
            postgresql_where=NOT_DELETED,
        ),
    )


class Content(Base):
    """A master draft (docs/03 §4.C, docs/05 §2). Platform-neutral; each platform's version is a variant."""

    __tablename__ = "contents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(200), default="")
    summary: Mapped[str] = mapped_column(String(500), default="")
    body_md: Mapped[str] = mapped_column(Text, default="")
    content_type: Mapped[str] = mapped_column(String(16))
    topics: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    source_ref: Mapped[str | None] = mapped_column(String(500))
    # The idea it was written from; an idea's contents are found through this, not stored on it.
    idea_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ideas.id", ondelete="RESTRICT"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    published_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]

    variants: Mapped[list["ContentVariant"]] = relationship(
        back_populates="content", order_by="ContentVariant.platform_code"
    )

    __table_args__ = (
        CheckConstraint(_in("status", CONTENT_STATUSES), name="status"),
        CheckConstraint(_in("content_type", CONTENT_TYPES), name="content_type"),
        Index("ix_contents_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_contents_owner_id_updated_at", "owner_id", "updated_at"),
    )


class ContentVariant(Base):
    """One platform's version of a content (docs/03 §4.C, §5.2).

    ``version`` counts content writes only (body, tags, media…): approving does not change it, so
    "approve what I looked at" and "publish what was approved" can both compare it.
    """

    __tablename__ = "content_variants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contents.id", ondelete="RESTRICT"))
    platform_code: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(500), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(default=list)
    extra: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(16), default="empty")
    version: Mapped[int] = mapped_column(default=0)
    validation: Mapped[dict[str, Any] | None]
    validation_ok: Mapped[bool] = mapped_column(default=False)
    word_count: Mapped[dict[str, Any]] = mapped_column(default=dict)
    agent_modified_at: Mapped[datetime | None]
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    content: Mapped[Content] = relationship(back_populates="variants")
    # Read-only: writes replace the rows with statements (services/contents.py), because swapping
    # objects that share a primary key in one flush is something the unit of work gets wrong.
    media: Mapped[list["VariantMedia"]] = relationship(order_by="VariantMedia.position", viewonly=True)

    __table_args__ = (
        CheckConstraint(_in("status", VARIANT_STATUSES), name="status"),
        UniqueConstraint("content_id", "platform_code"),
        Index("ix_content_variants_validation_ok", "validation_ok"),
    )


class VariantMedia(Base):
    """What a variant has attached right now, in order (docs/03 §4.C)."""

    __tablename__ = "variant_media"

    variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_variants.id", ondelete="RESTRICT"), primary_key=True
    )
    material_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("materials.id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    position: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(16))

    material: Mapped[Material] = relationship()

    __table_args__ = (CheckConstraint(_in("role", MEDIA_ROLES), name="role"),)


class WordlistEntry(Base):
    """A term the validation hints at: sensitive words and commercial markers (docs/05 §3)."""

    __tablename__ = "wordlist_entries"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    list: Mapped[str] = mapped_column(String(16))
    term: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("list", WORDLISTS), name="list"),
        UniqueConstraint("owner_id", "list", "term"),
    )


class PublishJob(Base):
    """One "publish this content to these accounts" request (docs/03 §4.D). Its status is a summary
    of its targets, rewritten whenever one of them changes (§5.3)."""

    __tablename__ = "publish_jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    content_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("contents.id", ondelete="RESTRICT"), index=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(16), default="active")
    scheduled_at: Mapped[datetime | None]
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    request_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    completed_at: Mapped[datetime | None]

    content: Mapped[Content] = relationship()
    targets: Mapped[list["PublishTarget"]] = relationship(
        back_populates="job", order_by="PublishTarget.created_at, PublishTarget.id"
    )

    __table_args__ = (
        CheckConstraint(_in("status", PUBLISH_JOB_STATUSES), name="status"),
        UniqueConstraint("created_by", "idempotency_key"),
        Index("ix_publish_jobs_created_by_created_at", "created_by", "created_at"),
    )


class PublishTarget(Base):
    """One variant to one account through one channel (docs/03 §4.D, §5.4)."""

    __tablename__ = "publish_targets"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("publish_jobs.id", ondelete="RESTRICT"))
    variant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_variants.id", ondelete="RESTRICT"), index=True
    )
    variant_version: Mapped[int]
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"))
    channel_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("channels.id", ondelete="RESTRICT"))
    state: Mapped[str] = mapped_column(String(16), default="pending")
    handle: Mapped[str | None] = mapped_column(String(200))
    filled_url: Mapped[str | None] = mapped_column(String(1000))
    post_url: Mapped[str | None] = mapped_column(String(1000))
    external_id: Mapped[str | None] = mapped_column(String(200))
    scheduled_at: Mapped[datetime | None]
    auto_submit: Mapped[bool] = mapped_column(default=False)
    payload: Mapped[dict[str, Any] | None]
    payload_sha256: Mapped[str | None] = mapped_column(String(64))
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    confirmed_at: Mapped[datetime | None]
    confirmed_via: Mapped[str | None] = mapped_column(String(8))
    published_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(Text)
    # A stable code and its numbers, so the UI says it in the person's language (docs/09 §2);
    # ``error`` is the English fallback.
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_params: Mapped[dict[str, Any] | None]
    attempts: Mapped[int] = mapped_column(default=0)
    logs: Mapped[list[Any]] = mapped_column(default=list)  # [{at, event, detail}]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    job: Mapped[PublishJob] = relationship(back_populates="targets")
    variant: Mapped[ContentVariant] = relationship()
    account: Mapped[Account] = relationship()
    channel: Mapped[Channel | None] = relationship()

    __table_args__ = (
        CheckConstraint(_in("state", TARGET_STATES), name="state"),
        CheckConstraint(_in("confirmed_via", CONFIRM_VIAS), name="confirmed_via"),
        UniqueConstraint("job_id", "variant_id", "account_id"),
        Index("ix_publish_targets_state", "state"),
        Index("ix_publish_targets_scheduled_at", "scheduled_at"),
        Index("ix_publish_targets_account_id_published_at", "account_id", "published_at"),
        Index("ix_publish_targets_account_id_payload_sha256", "account_id", "payload_sha256"),
    )


class MetricImport(Base):
    """One CSV metrics import batch (docs/03 §4.D, docs/04 §5).

    Tracks upload, preview mapping, commit totals, and rollback state. Rollback deletes only
    snapshots whose ``import_id`` equals this batch's id (newly created rows); pre-existing rows
    whose values were overwritten retain their prior ``import_id``.
    """

    __tablename__ = "metric_imports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(32), default="account_snapshots")
    file_name: Mapped[str] = mapped_column(String(255))
    platform_code: Mapped[str | None] = mapped_column(String(32))
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"))
    mapping: Mapped[dict[str, Any]] = mapped_column(default=dict)
    rows_total: Mapped[int] = mapped_column(default=0)
    rows_created: Mapped[int] = mapped_column(default=0)
    rows_updated: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    committed_at: Mapped[datetime | None]
    rolled_back_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint(_in("kind", IMPORT_KINDS), name="kind"),
        CheckConstraint(_in("status", IMPORT_STATUSES), name="status"),
        Index("ix_metric_imports_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_metric_imports_account_id", "account_id"),
    )


class AccountSnapshot(Base):
    """One daily metric snapshot for an account (docs/03 §4.B, docs/04 §5).

    Missing metrics stay NULL, never 0. Multiple sources on the same date coexist; analytics pick
    the highest-trust source (``api > mcp > import > manual``).
    """

    __tablename__ = "account_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    captured_on: Mapped[date]
    followers: Mapped[int | None] = mapped_column(BigInteger)
    following: Mapped[int | None] = mapped_column(BigInteger)
    posts_count: Mapped[int | None] = mapped_column(BigInteger)
    likes_total: Mapped[int | None] = mapped_column(BigInteger)
    reads_total: Mapped[int | None] = mapped_column(BigInteger)
    collects_total: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(8))
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)
    import_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("metric_imports.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("source", METRIC_SOURCES), name="source"),
        UniqueConstraint("account_id", "captured_on", "source"),
        Index("ix_account_snapshots_account_id_captured_on", "account_id", "captured_on"),
        Index("ix_account_snapshots_import_id", "import_id"),
    )


class PostMetricSnapshot(Base):
    """One reading of a published post's numbers (docs/03 §4.D, docs/06 §3). Missing numbers stay
    NULL, never 0. ``window_kind`` comes from how long after publishing it was read."""

    __tablename__ = "post_metric_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    target_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("publish_targets.id", ondelete="CASCADE"))
    # Not "window": WINDOW is an SQL keyword.
    window_kind: Mapped[str] = mapped_column(String(8))
    captured_at: Mapped[datetime]
    views: Mapped[int | None] = mapped_column(BigInteger)
    likes: Mapped[int | None] = mapped_column(BigInteger)
    comments: Mapped[int | None] = mapped_column(BigInteger)
    shares: Mapped[int | None] = mapped_column(BigInteger)
    saves: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(8))
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)
    import_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("metric_imports.id", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("window_kind", WINDOW_KINDS), name="window_kind"),
        CheckConstraint(_in("source", METRIC_SOURCES), name="source"),
        Index("ix_post_metric_snapshots_target_window_captured", "target_id", "window_kind", "captured_at"),
        Index("ix_post_metric_snapshots_import_id", "import_id"),
    )


class Idea(Base):
    """A topic in the ideas board (docs/07 §7). The order of the statuses is the usual path, not a rule."""

    __tablename__ = "ideas"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(200))
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="inbox")
    source_url: Mapped[str | None] = mapped_column(String(1000))
    topics: Mapped[list[str]] = mapped_column(default=list)
    score: Mapped[int | None]
    scheduled_for: Mapped[date | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint(_in("status", IDEA_STATUSES), name="status"),
        CheckConstraint("score IS NULL OR (score >= 0 AND score <= 100)", name="score"),
        Index("ix_ideas_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_ideas_owner_id_scheduled_for", "owner_id", "scheduled_for"),
    )


class Bookmark(Base):
    """Someone else's post, kept as an excerpt and taken apart (docs/07 §8). Never the full text."""

    __tablename__ = "bookmarks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    platform_code: Mapped[str] = mapped_column(String(32))
    url: Mapped[str] = mapped_column(String(1000))
    author: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    excerpt: Mapped[str] = mapped_column(Text, default="")
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    hook: Mapped[str] = mapped_column(Text, default="")
    structure: Mapped[str] = mapped_column(Text, default="")
    takeaway: Mapped[str] = mapped_column(Text, default="")
    topics: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(16), default="inbox")
    idea_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ideas.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint(_in("status", BOOKMARK_STATUSES), name="status"),
        UniqueConstraint("owner_id", "url"),
        Index("ix_bookmarks_owner_id_created_at", "owner_id", "created_at"),
    )


class ExtensionTask(Base):
    """A prefill waiting for the browser extension (docs/05 §5.2). Its id is the target's ``handle``.

    queued → claimed (the extension took it) → filled (the page is ready, a person publishes) →
    published (the extension saw the post's URL). failed / cancelled end it early. The extension
    never submits: ``filled`` hands the target to the person (``awaiting_manual``).
    """

    __tablename__ = "extension_tasks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    channel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channels.id", ondelete="RESTRICT"))
    target_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("publish_targets.id", ondelete="CASCADE"), index=True
    )
    state: Mapped[str] = mapped_column(String(16), default="queued")
    platform_code: Mapped[str] = mapped_column(String(32))
    # What the extension needs to fill the page: the frozen payload, the publish page, the fields.
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    unfilled: Mapped[list[Any]] = mapped_column(default=list)
    error: Mapped[str | None] = mapped_column(Text)
    post_url: Mapped[str | None] = mapped_column(String(1000))
    claimed_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint(_in("state", EXTENSION_TASK_STATES), name="state"),
        Index("ix_extension_tasks_channel_state", "channel_id", "state"),
    )


class Webhook(Base):
    """Instance-wide outbound notification target (admin-only, docs/03 §4.F, docs/09 §6).

    The signing secret is stored as Fernet ciphertext in ``secret_enc`` and never returned after
    creation or rotation.
    """

    __tablename__ = "webhooks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(1000))
    secret_enc: Mapped[str] = mapped_column(Text)
    events: Mapped[list[str]] = mapped_column(default=list)
    enabled: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    @property
    def has_secret(self) -> bool:
        return bool(self.secret_enc)

    __table_args__ = (Index("ix_webhooks_enabled", "enabled"),)


class WebhookDelivery(Base):
    """One delivery attempt for a webhook event (docs/03 §4.F, docs/09 §6).

    ``delivery_id`` is stable across retries of the same event to this webhook and is sent in
    ``X-Banyan-Delivery`` so receivers can deduplicate. Rows cascade when their webhook is deleted.
    """

    __tablename__ = "webhook_deliveries"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    webhook_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("webhooks.id", ondelete="CASCADE"))
    delivery_id: Mapped[uuid.UUID]
    event: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    attempt: Mapped[int] = mapped_column(default=1)
    success: Mapped[bool] = mapped_column(default=False)
    status_code: Mapped[int | None]
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        CheckConstraint("attempt >= 1", name="attempt"),
        Index("ix_webhook_deliveries_webhook_created", "webhook_id", "created_at"),
        Index("ix_webhook_deliveries_delivery_id", "delivery_id"),
    )


class Report(Base):
    """Weekly analytics report for one user (docs/03 §4.E, docs/06 §6).

    Upserted on ``(owner_id, period_start)`` where ``period_start`` is the Monday date in
    ``BANYAN_TIMEZONE`` and ``period_end`` is the Sunday six days later.
    """

    __tablename__ = "reports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    period_start: Mapped[date]
    period_end: Mapped[date]
    body_md: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        UniqueConstraint("owner_id", "period_start"),
        Index("ix_reports_owner_id_period_start", "owner_id", "period_start"),
        Index("ix_reports_owner_id_created_at", "owner_id", "created_at"),
    )


class AgentRun(Base):
    """Every MCP / agent tool invocation, kept for ``BANYAN_AGENT_RUNS_RETENTION_DAYS`` (docs/03 §4.F).

    ``token_id`` and ``owner_id`` deliberately carry NO foreign keys (docs/03 §6): revoking or
    removing a token/user must never cascade-delete agent execution traces.
    """

    __tablename__ = "agent_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_id)
    token_id: Mapped[uuid.UUID | None]
    owner_id: Mapped[uuid.UUID | None]
    mcp_session_id: Mapped[str | None] = mapped_column(String(128))
    tool: Mapped[str] = mapped_column(String(128))
    arguments: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))
    result_summary: Mapped[str] = mapped_column(Text, default="")
    duration_ms: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("status", AGENT_RUN_STATUSES), name="status"),
        CheckConstraint("duration_ms >= 0", name="duration_ms"),
        Index("ix_agent_runs_created_at", "created_at"),
        Index("ix_agent_runs_token_id_created_at", "token_id", "created_at"),
        Index("ix_agent_runs_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_agent_runs_tool_created_at", "tool", "created_at"),
    )
