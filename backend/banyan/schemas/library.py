"""Accounts, channels and materials (docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import Field

from .common import Model

AccountStatus = Literal["active", "expiring", "expired", "disabled"]
MaterialKind = Literal["image", "video", "audio", "document", "template", "hook", "tagset", "note"]
TextKind = Literal["template", "hook", "tagset", "note"]
License = Literal["original", "licensed", "cc0", "unknown"]


class AccountOut(Model):
    id: uuid.UUID
    platform_code: str
    handle: str | None
    display_name: str
    avatar_url: str | None
    profile_url: str | None
    status: AccountStatus
    positioning: str
    cadence: str
    notes: str | None
    is_default: bool
    last_verified_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AccountCreateIn(Model):
    platform_code: str = Field(min_length=1, max_length=32)
    display_name: str = Field(default="", max_length=120)
    handle: str | None = Field(default=None, max_length=120)
    avatar_url: str | None = Field(default=None, max_length=500)
    profile_url: str | None = Field(default=None, max_length=500)
    positioning: str = Field(default="", max_length=10_000)
    cadence: str = Field(default="", max_length=200)
    notes: str | None = Field(default=None, max_length=10_000)


class AccountUpdateIn(Model):
    display_name: str | None = Field(default=None, max_length=120)
    handle: str | None = Field(default=None, max_length=120)
    avatar_url: str | None = Field(default=None, max_length=500)
    profile_url: str | None = Field(default=None, max_length=500)
    positioning: str | None = Field(default=None, max_length=10_000)
    cadence: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=10_000)
    status: Literal["active", "disabled"] | None = None
    is_default: bool | None = None


class ChannelOut(Model):
    id: uuid.UUID
    name: str
    kind: Literal["manual", "extension", "mcp", "api"]
    is_shared: bool
    enabled: bool
    health_status: Literal["ok", "degraded", "down", "unknown"]
    health_checked_at: datetime | None
    built_in: bool


class MaterialOut(Model):
    id: uuid.UUID
    kind: MaterialKind
    title: str
    body: str | None
    mime: str | None
    size_bytes: int | None
    width: int | None
    height: int | None
    duration_s: int | None
    sha256: str | None
    tags: list[str]
    license: License
    license_expires_on: date | None
    source_url: str | None
    has_file: bool
    has_thumbnail: bool
    created_at: datetime


class MaterialUploadOut(Model):
    material: MaterialOut
    deduplicated: bool = Field(description="True when the same file was already in the library")


class TextMaterialIn(Model):
    kind: TextKind
    title: str = Field(default="", max_length=200)
    body: str = Field(min_length=1, max_length=100_000)
    tags: list[str] = Field(default_factory=list, max_length=50)
    source_url: str | None = Field(default=None, max_length=500)


class MaterialUpdateIn(Model):
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=100_000)
    tags: list[str] | None = Field(default=None, max_length=50)
    license: License | None = None
    license_expires_on: date | None = None
    source_url: str | None = Field(default=None, max_length=500)
