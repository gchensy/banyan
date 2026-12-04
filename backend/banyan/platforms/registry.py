"""The platform capability registry: everything Banyan knows about a platform, as data (docs/02 §4).

Adding a platform means adding an entry here. Values are 2026-12 reference values; platforms change
them, and they only drive validation and hints. Where a limit could not be verified it is left as
``None`` and simply not checked: a guessed limit that wrongly blocks a post is worse than none
("only what platforms make easy", docs/02 §1).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

ContentType = Literal["dynamic", "article", "video"]
RiskLevel = Literal["low", "medium", "high"]
TagSyntax = Literal["hash", "hash_wrapped", "list"]
BodyCounter = Literal["plain", "x_weighted"]
BodyFormat = Literal["plain", "markdown"]
MediaKind = Literal["image", "video"]
CoverRule = Literal["required", "optional"]
# What the browser extension can put on a publish page (docs/02 §4). The names are shared verbatim with the
# extension's TypeScript and the task payload's `fields`.
ExtensionField = Literal["title", "body", "tags", "media", "cover"]

CONTENT_TYPES: tuple[ContentType, ...] = ("dynamic", "article", "video")


@dataclass(frozen=True)
class Ratio:
    width: int
    height: int

    @property
    def value(self) -> float:
        return self.width / self.height

    def __str__(self) -> str:
        return f"{self.width}:{self.height}"


@dataclass(frozen=True)
class ContentRules:
    """What one content type on one platform accepts."""

    publish_url: str
    tag_syntax: TagSyntax
    title_required: bool = False
    title_max: int | None = None
    body_counter: BodyCounter = "plain"
    body_max: int | None = None
    body_recommended: tuple[int, int] | None = None
    body_format: BodyFormat = "plain"
    thread: bool = False
    # Attached media (inline images or the video), not counting a cover.
    media_kinds: frozenset[MediaKind] = frozenset({"image"})
    media_min: int = 0
    media_max: int | None = None
    media_ratio_hint: tuple[Ratio, ...] = ()
    cover: CoverRule | None = None
    cover_ratio_hint: tuple[Ratio, ...] = ()
    tag_max: int | None = None
    # Fields the browser extension fills reliably on this content type's publish page (docs/05 §5.2),
    # decided by the P2 spike. Per content type because the pages differ: 小红书's 图文 and 视频 tabs,
    # B站's 动态, 投稿 and 专栏 editors. Empty means the extension only opens the publish page.
    extension_fills: frozenset[ExtensionField] = frozenset()


# eq=False: identity equality and hash. The registry holds one instance per platform, and the
# MappingProxyType field would make a field-wise hash raise TypeError.
@dataclass(frozen=True, eq=False)
class PlatformCapability:
    code: str
    name_zh: str
    name_en: str
    risk_level: RiskLevel
    profile_url_template: str
    content_types: Mapping[ContentType, ContentRules]
    # How the platform's own numbers map onto Banyan's metrics, for analytics (docs/06 §8).
    notes: str = ""
    # What each metric is called on the platform, (zh, en): the metrics form says "转帖" on X and
    # "赞同" on 知乎 rather than one generic word (docs/06 §2).
    metric_labels: Mapping[str, tuple[str, str]] = field(default_factory=lambda: MappingProxyType({}))

    def rules(self, content_type: str) -> ContentRules | None:
        for kind, rules in self.content_types.items():
            if kind == content_type:
                return rules
        return None


R3_4, R16_9, R1_1, R9_16 = Ratio(3, 4), Ratio(16, 9), Ratio(1, 1), Ratio(9, 16)


def _platform(
    code: str,
    name_zh: str,
    name_en: str,
    risk_level: RiskLevel,
    profile_url_template: str,
    content_types: dict[ContentType, ContentRules],
    notes: str,
) -> PlatformCapability:
    return PlatformCapability(
        code,
        name_zh,
        name_en,
        risk_level,
        profile_url_template,
        MappingProxyType(content_types),
        notes=notes,
        metric_labels=MappingProxyType(METRIC_LABELS[code]),
    )


# docs/06 §2: the platform's word for each metric. Cross-platform comparisons stay on rates; these
# only tell a person which number on the platform to copy into which field.
METRIC_LABELS: dict[str, dict[str, tuple[str, str]]] = {
    "xiaohongshu": {
        "views": ("观看", "Views"),
        "likes": ("点赞", "Likes"),
        "comments": ("评论", "Comments"),
        "shares": ("分享", "Shares"),
        "saves": ("收藏", "Saves"),
    },
    "x": {
        "views": ("展示", "Impressions"),
        "likes": ("喜欢", "Likes"),
        "comments": ("回复", "Replies"),
        "shares": ("转帖", "Reposts"),
        "saves": ("书签", "Bookmarks"),
    },
    "bilibili": {
        "views": ("播放 / 阅读", "Plays / reads"),
        "likes": ("点赞", "Likes"),
        "comments": ("评论", "Comments"),
        "shares": ("分享", "Shares"),
        "saves": ("收藏", "Favourites"),
    },
    "zhihu": {
        "views": ("阅读", "Reads"),
        "likes": ("赞同", "Upvotes"),
        "comments": ("评论", "Comments"),
        "shares": ("分享", "Shares"),
        "saves": ("收藏", "Saves"),
    },
}


_XHS_PUBLISH = "https://creator.xiaohongshu.com/publish/publish"
_X_PUBLISH = "https://x.com/compose/post"
# The P2 spike (docs/05 §5.2): the composer takes the first post and the media; a thread does not fill.
_X_FILLS: frozenset[ExtensionField] = frozenset({"body", "media"})

PLATFORMS: Mapping[str, PlatformCapability] = MappingProxyType(
    {
        p.code: p
        for p in (
            _platform(
                "xiaohongshu",
                "小红书",
                "Xiaohongshu (RED)",
                "high",
                "https://www.xiaohongshu.com/user/profile/{handle}",
                {
                    "dynamic": ContentRules(
                        publish_url=_XHS_PUBLISH,
                        tag_syntax="hash_wrapped",
                        title_required=True,
                        title_max=20,
                        body_max=1000,
                        media_min=1,
                        media_max=18,
                        media_ratio_hint=(R3_4,),
                    ),
                    "video": ContentRules(
                        publish_url=_XHS_PUBLISH,
                        tag_syntax="hash_wrapped",
                        title_required=True,
                        title_max=20,
                        body_max=1000,
                        media_kinds=frozenset({"video"}),
                        media_min=1,
                        media_max=1,
                        media_ratio_hint=(R3_4, R9_16),
                        cover="optional",
                        cover_ratio_hint=(R3_4,),
                    ),
                },
                "views = 观看; saves = 收藏",
            ),
            _platform(
                "x",
                "X",
                "X",
                "low",
                "https://x.com/{handle}",
                {
                    "dynamic": ContentRules(
                        publish_url=_X_PUBLISH,
                        tag_syntax="hash",
                        body_counter="x_weighted",
                        body_max=280,
                        thread=True,
                        media_max=4,
                        media_ratio_hint=(R16_9, R1_1),
                        tag_max=2,
                        extension_fills=_X_FILLS,
                    ),
                    "video": ContentRules(
                        publish_url=_X_PUBLISH,
                        tag_syntax="hash",
                        body_counter="x_weighted",
                        body_max=280,
                        thread=True,
                        media_kinds=frozenset({"video"}),
                        media_min=1,
                        media_max=1,
                        tag_max=2,
                        extension_fills=_X_FILLS,
                    ),
                },
                "views = impressions; shares = reposts; saves = bookmarks",
            ),
            _platform(
                "bilibili",
                "B站",
                "Bilibili",
                "medium",
                "https://space.bilibili.com/{handle}",
                {
                    "video": ContentRules(
                        publish_url="https://member.bilibili.com/platform/upload/video/frame",
                        tag_syntax="list",
                        title_required=True,
                        title_max=80,
                        body_max=2000,
                        media_kinds=frozenset({"video"}),
                        media_min=1,
                        media_max=1,
                        cover="required",
                        cover_ratio_hint=(R16_9,),
                        tag_max=10,
                        # The cover is untested: B站 picks a frame itself, a custom one goes through a
                        # crop dialog.
                        extension_fills=frozenset({"media", "title", "body", "tags"}),
                    ),
                    # 1000 characters and 9 images, per Bilibili's own help post (2026-12).
                    "dynamic": ContentRules(
                        publish_url="https://t.bilibili.com/",
                        tag_syntax="hash_wrapped",
                        body_max=1000,
                        media_max=9,
                        # Images: paste and drop did not take them, and the upload box makes its file
                        # input only when clicked; untested past that.
                        extension_fills=frozenset({"body"}),
                    ),
                    # Title and body limits not verified: not checked.
                    "article": ContentRules(
                        publish_url="https://member.bilibili.com/platform/upload/text/edit",
                        tag_syntax="list",
                        title_required=True,
                        body_format="markdown",
                        cover="optional",
                        cover_ratio_hint=(R16_9,),
                        # Topics are a search-and-pick dialog, not a tag field; the cover is optional.
                        extension_fills=frozenset({"title", "body"}),
                    ),
                },
                "views = 播放 / 阅读; saves = 收藏 (投币 kept in raw)",
            ),
            _platform(
                "zhihu",
                "知乎",
                "Zhihu",
                "low",
                "https://www.zhihu.com/people/{handle}",
                {
                    "article": ContentRules(
                        publish_url="https://zhuanlan.zhihu.com/write",
                        tag_syntax="list",
                        title_required=True,
                        title_max=100,
                        body_format="markdown",
                        body_recommended=(1500, 4000),
                    ),
                },
                "views = 阅读; likes = 赞同",
            ),
        )
    }
)


def get_platform(code: str) -> PlatformCapability | None:
    return PLATFORMS.get(code)
