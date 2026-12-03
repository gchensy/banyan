"""Validation rules for a platform variant, as pure functions (docs/05 §3).

Everything here works on plain data and the registry, so REST, MCP and the editor's live preview
all get the same answer. Two rules from docs/05 §3 need the database or the network and live in
``services/`` instead: the duplicate-post check and the link reachability hint.

Issue levels: ``block`` stops a variant from becoming ``valid``; ``warn`` and ``info`` are shown
but never block.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from .registry import ContentRules, MediaKind, PlatformCapability, Ratio, TagSyntax, get_platform
from .vendor.twitter_text import parse_tweet

Level = Literal["block", "warn", "info"]
Role = Literal["cover", "inline", "video"]
RATIO_TOLERANCE = 0.10


@dataclass(frozen=True)
class MediaItem:
    kind: MediaKind
    role: Role = "inline"
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class VariantDraft:
    content_type: str
    title: str = ""
    body: str = ""
    tags: Sequence[str] = ()
    thread: Sequence[str] = ()  # X: the replies after the first post
    media: Sequence[MediaItem] = ()


@dataclass(frozen=True)
class Issue:
    level: Level
    rule: str
    message: str
    path: str
    # Numbers the UI needs to phrase the message in its own language.
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Validation:
    ok: bool
    issues: list[Issue]
    word_count: dict[str, int]


# --- counting ------------------------------------------------------------------------------------


def x_weighted_length(text: str) -> int:
    """X's weighted length (twitter-text v3: CJK and most symbols weigh 2, an emoji 2, a URL 23)."""
    return int(cast(Any, parse_tweet(text)).weightedLength)


def plain_length(text: str) -> int:
    """Characters as people count them on Chinese platforms: code points after NFC normalisation."""
    return len(unicodedata.normalize("NFC", text))


def count(text: str, counter: str) -> int:
    return x_weighted_length(text) if counter == "x_weighted" else plain_length(text)


# --- tags ----------------------------------------------------------------------------------------

_TAG_EDGES = re.compile(r"^[#＃\s]+|[#＃\s]+$")
_TAG_BREAKERS = re.compile(r"[#＃\s]")


def normalise_tag(raw: str) -> str:
    """Tags are stored without their syntax: ``#开源#`` and ``#开源`` both become ``开源``."""
    return _TAG_EDGES.sub("", raw)


def clean_tags(tags: Iterable[str]) -> list[str]:
    """Normalised, non-empty, de-duplicated (ignoring case), first occurrence wins."""
    seen: set[str] = set()
    words: list[str] = []
    for tag in tags:
        word = normalise_tag(tag)
        if word and word.casefold() not in seen:
            seen.add(word.casefold())
            words.append(word)
    return words


def render_tag(word: str, syntax: TagSyntax) -> str:
    return f"#{word}#" if syntax == "hash_wrapped" else f"#{word}"


def render_tags(tags: Iterable[str], syntax: TagSyntax, *, skip_in: str = "") -> str:
    """The tags as they go into the post body; ``list`` platforms take tags in a separate field.
    Tags already written in ``skip_in`` (the body) are not added a second time."""
    if syntax == "list":
        return ""
    rendered = (render_tag(word, syntax) for word in clean_tags(tags))
    return " ".join(r for r in rendered if r not in skip_in)


def compose_body(body: str, tags: Sequence[str], syntax: TagSyntax) -> str:
    """The body exactly as it will be posted: in-body tag syntaxes append the rendered tags."""
    rendered = render_tags(tags, syntax, skip_in=body)
    if not rendered:
        return body
    return f"{body.rstrip()}\n\n{rendered}" if body.strip() else rendered


# --- media ---------------------------------------------------------------------------------------


def ratio_matches(width: int | None, height: int | None, hints: Sequence[Ratio]) -> bool:
    """True when there is nothing to compare, or the media is within 10% of one of the hints."""
    if not hints or not width or not height:
        return True
    actual = width / height
    return any(abs(actual - hint.value) / hint.value <= RATIO_TOLERANCE for hint in hints)


def _ratios(hints: Sequence[Ratio]) -> str:
    return " or ".join(str(h) for h in hints)


def _check_media(rules: ContentRules, media: Sequence[MediaItem]) -> list[Issue]:
    issues: list[Issue] = []
    # ``media[i]`` paths index the variant's whole media list (covers included), so the editor can
    # point at the very item, whatever kind of issue it is.
    attached = [(i, m) for i, m in enumerate(media) if m.role != "cover"]
    covers = [m for m in media if m.role == "cover"]

    wrong_kind = [(i, m) for i, m in attached if m.kind not in rules.media_kinds]
    for i, m in wrong_kind:
        issues.append(
            Issue(
                "block",
                "media_kind",
                f"This post type takes {'/'.join(sorted(rules.media_kinds))} only",
                f"media[{i}]",
                {"allowed": sorted(rules.media_kinds), "kind": m.kind},
            )
        )
    usable = len(attached) - len(wrong_kind)
    if usable < rules.media_min:
        noun = "video" if rules.media_kinds == {"video"} else "image"
        issues.append(
            Issue(
                "block",
                "media_min",
                f"Needs at least {rules.media_min} {noun}{'s' if rules.media_min > 1 else ''}",
                "media",
                {"min": rules.media_min, "actual": usable},
            )
        )
    if rules.media_max is not None and usable > rules.media_max:
        issues.append(
            Issue(
                "block",
                "media_max",
                f"At most {rules.media_max} allowed",
                "media",
                {"max": rules.media_max, "actual": usable},
            )
        )
    for i, m in attached:
        if m.kind in rules.media_kinds and not ratio_matches(m.width, m.height, rules.media_ratio_hint):
            issues.append(
                Issue(
                    "warn",
                    "media_ratio",
                    f"Works best at {_ratios(rules.media_ratio_hint)}",
                    f"media[{i}]",
                    {
                        "expected": [str(h) for h in rules.media_ratio_hint],
                        "width": m.width,
                        "height": m.height,
                    },
                )
            )

    if rules.cover == "required" and not covers:
        issues.append(Issue("block", "cover_required", "A cover image is required", "cover"))
    if rules.cover is None and covers:
        issues.append(Issue("warn", "cover_unused", "This platform does not use a separate cover", "cover"))
    for m in covers:
        if not ratio_matches(m.width, m.height, rules.cover_ratio_hint):
            issues.append(
                Issue(
                    "warn",
                    "cover_ratio",
                    f"Covers work best at {_ratios(rules.cover_ratio_hint)}",
                    "cover",
                    {
                        "expected": [str(h) for h in rules.cover_ratio_hint],
                        "width": m.width,
                        "height": m.height,
                    },
                )
            )
    return issues


# --- word lists ----------------------------------------------------------------------------------


def find_terms(text: str, terms: Iterable[str]) -> list[tuple[str, int]]:
    """Every occurrence of every term, as ``(term, offset in text)``. Ignores case; changes nothing."""
    hits: list[tuple[str, int]] = []
    for term in {t.strip() for t in terms if t.strip()}:
        hits.extend((term, m.start()) for m in re.finditer(re.escape(term), text, re.IGNORECASE))
    return sorted(hits, key=lambda hit: (hit[1], hit[0]))


# --- the whole variant ---------------------------------------------------------------------------


def validate(
    platform: PlatformCapability | str,
    draft: VariantDraft,
    *,
    sensitive_terms: Iterable[str] = (),
    commercial_terms: Iterable[str] = (),
) -> Validation:
    capability = get_platform(platform) if isinstance(platform, str) else platform
    if capability is None:
        issue = Issue("block", "platform", f"Unknown platform {platform!r}", "platform")
        return Validation(False, [issue], {"title": 0, "body": 0})
    rules = capability.rules(draft.content_type)
    if rules is None:
        supported = ", ".join(capability.content_types)
        issue = Issue(
            "block",
            "content_type",
            f"{capability.name_en} does not take '{draft.content_type}' posts (only {supported})",
            "content_type",
            {"supported": list(capability.content_types)},
        )
        return Validation(False, [issue], {"title": 0, "body": 0})

    issues: list[Issue] = []
    title = draft.title.strip()
    title_len = plain_length(title)
    if rules.title_required and not title:
        issues.append(Issue("block", "title_required", "A title is required", "title"))
    if rules.title_max is not None and title_len > rules.title_max:
        issues.append(
            Issue(
                "block",
                "title_length",
                f"Title is {title_len} characters; the limit is {rules.title_max}",
                "title",
                {"max": rules.title_max, "actual": title_len},
            )
        )

    body = compose_body(draft.body, draft.tags, rules.tag_syntax)
    body_len = count(body, rules.body_counter)
    if not draft.body.strip() and not draft.media:
        issues.append(Issue("block", "body_required", "The post is empty", "body"))
    if rules.body_max is not None and body_len > rules.body_max:
        issues.append(
            Issue(
                "block",
                "body_length",
                f"Body is {body_len} (platform count, tags included); the limit is {rules.body_max}",
                "body",
                {"max": rules.body_max, "actual": body_len, "counter": rules.body_counter},
            )
        )
    if rules.body_recommended is not None:
        low, high = rules.body_recommended
        if not low <= body_len <= high:
            issues.append(
                Issue(
                    "info",
                    "body_recommended",
                    f"{capability.name_en} posts usually do best at {low}–{high} characters",
                    "body",
                    {"min": low, "max": high, "actual": body_len},
                )
            )

    if draft.thread:
        if not rules.thread:
            issues.append(Issue("block", "thread_unsupported", "This platform has no threads", "thread"))
        else:
            for i, item in enumerate(draft.thread):
                length = count(item, rules.body_counter)
                if not item.strip():
                    issues.append(Issue("block", "thread_empty", "A thread item is empty", f"thread[{i}]"))
                elif rules.body_max is not None and length > rules.body_max:
                    issues.append(
                        Issue(
                            "block",
                            "thread_length",
                            f"Thread item {i + 2} is {length}; the limit is {rules.body_max}",
                            f"thread[{i}]",
                            {"max": rules.body_max, "actual": length},
                        )
                    )

    issues.extend(_check_media(rules, draft.media))

    tags = clean_tags(draft.tags)
    if rules.tag_syntax != "list":
        # In the body a space or a '#' ends the hashtag: "#open source" tags only "open".
        for i, word in enumerate(tags):
            if _TAG_BREAKERS.search(word):
                issues.append(
                    Issue(
                        "block",
                        "tag_invalid",
                        f"'{word}' cannot be a hashtag here: no spaces or '#' inside a tag",
                        f"tags[{i}]",
                        {"tag": word},
                    )
                )
    tag_count = len(tags)
    if rules.tag_max is not None and tag_count > rules.tag_max:
        issues.append(
            Issue(
                "warn",
                "tag_count",
                f"{tag_count} tags; {rules.tag_max} or fewer is recommended",
                "tags",
                {"max": rules.tag_max, "actual": tag_count},
            )
        )

    # Searched field by field, so `path` + `offset` point at the exact spot for the editor.
    fields = [
        ("title", draft.title),
        ("body", body),
        *((f"thread[{i}]", t) for i, t in enumerate(draft.thread)),
    ]
    for rule, terms in (
        ("sensitive_word", list(sensitive_terms)),
        ("commercial_word", list(commercial_terms)),
    ):
        for path, text in fields:
            for term, offset in find_terms(text, terms):
                issues.append(
                    Issue("info", rule, f"Contains '{term}'", path, {"term": term, "offset": offset})
                )

    ok = not any(issue.level == "block" for issue in issues)
    return Validation(ok, issues, {"title": title_len, "body": body_len})
