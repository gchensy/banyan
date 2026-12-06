"""Accounts, channels and materials (docs/09 §2)."""

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field

from .channels import (
    AccountChannelOut,
    AccountChannelUpdateIn,
    AccountLinkIn,
    ChannelCreatedOut,
    ChannelCreateIn,
    ChannelOut,
    ChannelUpdateIn,
    HealthStatus,
    PairingOut,
)
from .common import Model

AccountStatus = Literal["active", "expiring", "expired", "disabled"]
CredentialKind = Literal["api_token", "oauth"]
MaterialKind = Literal["image", "video", "audio", "document", "template", "hook", "tagset", "note"]
TextKind = Literal["template", "hook", "tagset", "note"]
License = Literal["original", "licensed", "cc0", "unknown"]
CropUnit = Literal["px", "normalized"]
CropOutputFormat = Literal["jpeg", "png", "webp"]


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
    has_credentials: bool = False
    credential_kind: CredentialKind | None = None
    credential_meta: dict[str, Any] | None = None
    credential_expires_at: datetime | None = None
    credential_rotated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AccountCredentialIn(Model):
    kind: CredentialKind = "api_token"
    secret: dict[str, str] = Field(min_length=1)
    meta: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime | None = None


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


class AccountCheckOut(Model):
    account: AccountOut
    checked: bool
    skipped_reason: str | None = None
    channel_id: uuid.UUID | None = None
    channel_kind: Literal["manual", "extension", "mcp", "api"] | None = None
    previous_status: AccountStatus
    status: AccountStatus
    health_status: HealthStatus | None = None
    error: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    checked_at: datetime


__all__ = [
    "AccountChannelOut",
    "AccountChannelUpdateIn",
    "AccountCheckOut",
    "AccountCreateIn",
    "AccountCredentialIn",
    "AccountLinkIn",
    "AccountOut",
    "AccountStatus",
    "AccountUpdateIn",
    "ChannelCreateIn",
    "ChannelCreatedOut",
    "ChannelOut",
    "ChannelUpdateIn",
    "CredentialKind",
    "CropBoxIn",
    "CropBoxOut",
    "CropFocalOut",
    "CropMetaOut",
    "CropOutputFormat",
    "CropUnit",
    "License",
    "MaterialCropIn",
    "MaterialCropOut",
    "MaterialKind",
    "MaterialOut",
    "MaterialUpdateIn",
    "MaterialUploadOut",
    "PairingOut",
    "TextKind",
    "TextMaterialIn",
]


class CropBoxIn(Model):
    x: float = Field(ge=0, allow_inf_nan=False)
    y: float = Field(ge=0, allow_inf_nan=False)
    width: float = Field(gt=0, allow_inf_nan=False)
    height: float = Field(gt=0, allow_inf_nan=False)
    unit: CropUnit = "px"


class CropBoxOut(Model):
    x: int
    y: int
    width: int
    height: int


class CropFocalOut(Model):
    x: float
    y: float


class CropMetaOut(Model):
    mode: Literal["preset", "ratio", "box"]
    preset: str | None = None
    platform: str | None = None
    ratio: str | None = None
    box: CropBoxOut
    source_width: int
    source_height: int
    focal: CropFocalOut | None = None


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
    source_material_id: uuid.UUID | None = None
    crop_meta: CropMetaOut | None = None
    has_file: bool
    has_thumbnail: bool
    created_at: datetime


class MaterialUploadOut(Model):
    material: MaterialOut
    deduplicated: bool = Field(description="True when the same file was already in the library")


class MaterialCropIn(Model):
    preset: str | None = Field(default=None, max_length=64)
    platform: str | None = Field(default=None, max_length=32)
    ratio: str | None = Field(default=None, max_length=32)
    box: CropBoxIn | None = None
    focal_x: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    focal_y: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    output_format: CropOutputFormat | None = None
    title: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=50)


class MaterialCropOut(Model):
    material: MaterialOut
    deduplicated: bool = Field(description="True when the cropped image already existed in the library")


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
