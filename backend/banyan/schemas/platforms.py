from typing import Literal

from pydantic import Field

from ..platforms.registry import ContentRules, CropPreset, PlatformCapability
from .common import Model


class CropPresetOut(Model):
    code: str
    platform_code: str
    ratio: str
    ratio_width: int
    ratio_height: int
    label_zh: str
    label_en: str
    role: Literal["media", "cover"]
    content_types: list[Literal["dynamic", "article", "video"]]

    @classmethod
    def of(cls, preset: CropPreset) -> "CropPresetOut":
        return cls(
            code=preset.code,
            platform_code=preset.platform_code,
            ratio=str(preset.ratio),
            ratio_width=preset.ratio.width,
            ratio_height=preset.ratio.height,
            label_zh=preset.label_zh,
            label_en=preset.label_en,
            role=preset.role,
            content_types=list(preset.content_types),
        )


class ContentRulesOut(Model):
    publish_url: str
    tag_syntax: Literal["hash", "hash_wrapped", "list"]
    title_required: bool
    title_max: int | None
    body_counter: Literal["plain", "x_weighted"]
    body_max: int | None
    body_recommended: tuple[int, int] | None
    body_format: Literal["plain", "markdown"]
    thread: bool
    media_kinds: list[Literal["image", "video"]]
    media_min: int
    media_max: int | None
    media_ratio_hint: list[str]
    cover: Literal["required", "optional"] | None
    cover_ratio_hint: list[str]
    tag_max: int | None
    extension_fills: list[Literal["title", "body", "tags", "media", "cover"]] = Field(
        description="What the browser extension fills on this content type's publish page"
    )

    @classmethod
    def of(cls, rules: ContentRules) -> "ContentRulesOut":
        return cls(
            publish_url=rules.publish_url,
            tag_syntax=rules.tag_syntax,
            title_required=rules.title_required,
            title_max=rules.title_max,
            body_counter=rules.body_counter,
            body_max=rules.body_max,
            body_recommended=rules.body_recommended,
            body_format=rules.body_format,
            thread=rules.thread,
            media_kinds=sorted(rules.media_kinds),
            media_min=rules.media_min,
            media_max=rules.media_max,
            media_ratio_hint=[str(r) for r in rules.media_ratio_hint],
            cover=rules.cover,
            cover_ratio_hint=[str(r) for r in rules.cover_ratio_hint],
            tag_max=rules.tag_max,
            extension_fills=sorted(rules.extension_fills),
        )


class MetricLabel(Model):
    zh: str
    en: str


class PlatformOut(Model):
    code: str
    name_zh: str
    name_en: str
    risk_level: Literal["low", "medium", "high"]
    profile_url_template: str
    content_types: dict[str, ContentRulesOut]
    notes: str
    metric_labels: dict[str, MetricLabel] = Field(description="The platform's word for views, likes, …")
    crop_presets: list[CropPresetOut] = Field(
        default_factory=list, description="Recommended aspect-ratio crop presets for this platform"
    )

    @classmethod
    def of(cls, platform: PlatformCapability) -> "PlatformOut":
        return cls(
            code=platform.code,
            name_zh=platform.name_zh,
            name_en=platform.name_en,
            risk_level=platform.risk_level,
            profile_url_template=platform.profile_url_template,
            content_types={kind: ContentRulesOut.of(r) for kind, r in platform.content_types.items()},
            notes=platform.notes,
            metric_labels={
                name: MetricLabel(zh=zh, en=en) for name, (zh, en) in platform.metric_labels.items()
            },
            crop_presets=[CropPresetOut.of(preset) for preset in platform.crop_presets],
        )
