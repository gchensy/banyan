"""The platform registry and the validation rules (docs/02 §4, docs/05 §3)."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from banyan.actors import Actor
from banyan.config import Settings
from banyan.db.base import Database
from banyan.main import create_app
from banyan.platforms.registry import CONTENT_TYPES, PLATFORMS, R3_4, R16_9
from banyan.platforms.rules import (
    MediaItem,
    VariantDraft,
    compose_body,
    count,
    find_terms,
    normalise_tag,
    plain_length,
    ratio_matches,
    render_tags,
    validate,
    x_weighted_length,
)
from banyan.platforms.vendor.twitter_text import parse_tweet
from banyan.platforms.vendor.twitter_text.config import config
from banyan.services import identity

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "twitter_text_weighted.json").read_text())
V2 = {**config["version2"], "emoji_parsing_enabled": False}
CASES = [
    pytest.param(section, case, id=f"{section}:{case['description'][:50]}")
    for section, cases in FIXTURE["sections"].items()
    for case in cases
]


# --- X weighted counting: the official twitter-text conformance cases -----------------------------


@pytest.mark.parametrize(("section", "case"), CASES)
def test_twitter_text_conformance(section: str, case: dict[str, Any]) -> None:
    options = V2 if section == "WeightedTweetsCounterTest" else config["version3"]
    result: Any = parse_tweet(case["text"], options=options)
    for key, expected in case["expected"].items():
        assert getattr(result, key) == expected, key


def test_x_weighting_details_banyan_relies_on() -> None:
    assert x_weighted_length("hello") == 5
    assert x_weighted_length("你好") == 4  # CJK weighs 2
    assert x_weighted_length("…→") == 4  # so do most symbols, not just CJK
    assert x_weighted_length("👨‍👩‍👧") == 2  # one emoji sequence, however many code points
    assert x_weighted_length("https://example.com/a/very/long/path?with=query") == 23
    assert x_weighted_length("example.com") == 23  # bare domains are links too
    assert x_weighted_length("中" * 140) == 280


def test_plain_counting_is_nfc_code_points() -> None:
    assert plain_length("é") == 1  # é composed
    assert plain_length("小红书") == 3
    assert count("中", "x_weighted") == 2 and count("中", "plain") == 1


# --- tags ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "word"), [("#开源#", "开源"), ("#AI", "AI"), ("＃效率 ", "效率"), ("  ", "")]
)
def test_tags_are_stored_without_syntax(raw: str, word: str) -> None:
    assert normalise_tag(raw) == word


def test_tags_render_per_platform_syntax() -> None:
    tags = ["开源", "#AI#", ""]
    assert render_tags(tags, "hash") == "#开源 #AI"
    assert render_tags(tags, "hash_wrapped") == "#开源# #AI#"
    assert render_tags(tags, "list") == ""
    assert compose_body("正文 ", tags, "hash_wrapped") == "正文\n\n#开源# #AI#"
    assert compose_body("正文", tags, "list") == "正文"


# --- the registry --------------------------------------------------------------------------------


def test_registry_is_consistent() -> None:
    assert set(PLATFORMS) == {"xiaohongshu", "x", "bilibili", "zhihu"}
    for code, platform in PLATFORMS.items():
        assert platform.code == code
        assert platform.content_types and set(platform.content_types) <= set(CONTENT_TYPES)
        assert "{handle}" in platform.profile_url_template
        for rules in platform.content_types.values():
            assert rules.publish_url.startswith("https://")
            assert rules.media_min <= (rules.media_max if rules.media_max is not None else rules.media_min)
            # The extension fills only what the page has: a tag field only where tags are not in the body,
            # a cover only where the content type takes one, a title only where it has one (docs/02 §4).
            fills = rules.extension_fills
            assert fills <= {"title", "body", "tags", "media", "cover"}
            assert "tags" not in fills or rules.tag_syntax == "list"
            assert "cover" not in fills or rules.cover is not None
            assert "title" not in fills or rules.title_required or rules.title_max is not None
    assert [p.code for p in PLATFORMS.values() if p.risk_level == "high"] == ["xiaohongshu"]


def test_extension_fills_are_what_the_spike_verified() -> None:
    """docs/05 §5.2: only fields the P2 spike saw fill reliably; unverified pages only open."""
    fills = {
        (code, kind): sorted(rules.extension_fills)
        for code, platform in PLATFORMS.items()
        for kind, rules in platform.content_types.items()
    }
    assert fills == {
        ("xiaohongshu", "dynamic"): ["body", "media", "title"],
        ("xiaohongshu", "video"): [],
        ("x", "dynamic"): ["body", "media"],
        ("x", "video"): ["body", "media"],
        ("bilibili", "video"): ["body", "media", "tags", "title"],
        ("bilibili", "dynamic"): ["body"],
        ("bilibili", "article"): ["body", "media", "title"],
        ("zhihu", "article"): ["body", "media", "title"],
    }


def test_ratio_tolerance_is_ten_percent() -> None:
    assert ratio_matches(1080, 1440, (R3_4,))
    assert ratio_matches(1080, 1500, (R3_4,))  # 0.72 vs 0.75: within 10%
    assert not ratio_matches(1920, 1080, (R3_4,))
    assert ratio_matches(1920, 1080, (R3_4, R16_9))
    assert ratio_matches(None, None, (R3_4,))  # unknown size: nothing to say


# --- validating variants -------------------------------------------------------------------------


def rules_hit(result: Any) -> dict[str, str]:
    return {issue.rule: issue.level for issue in result.issues}


IMAGE = MediaItem("image", width=1080, height=1440)


def test_a_good_xiaohongshu_note_passes() -> None:
    draft = VariantDraft(
        "dynamic", title="一稿多发的三个坑", body="正文" * 100, tags=["开源"], media=[IMAGE] * 3
    )
    result = validate("xiaohongshu", draft)
    assert result.ok and result.issues == []
    assert result.word_count == {"title": 8, "body": 200 + 2 + 4}


def test_xiaohongshu_blocks_long_titles_missing_images_and_too_many() -> None:
    long_title = validate("xiaohongshu", VariantDraft("dynamic", title="标" * 21, body="x", media=[IMAGE]))
    assert not long_title.ok and rules_hit(long_title)["title_length"] == "block"
    no_images = validate("xiaohongshu", VariantDraft("dynamic", title="t", body="x"))
    assert rules_hit(no_images)["media_min"] == "block"
    too_many = validate("xiaohongshu", VariantDraft("dynamic", title="t", body="x", media=[IMAGE] * 19))
    assert rules_hit(too_many)["media_max"] == "block"


def test_tags_count_towards_the_body_limit() -> None:
    body = "字" * 995
    fits = validate("xiaohongshu", VariantDraft("dynamic", title="t", body=body, media=[IMAGE]))
    assert fits.ok
    over = validate(
        "xiaohongshu", VariantDraft("dynamic", title="t", body=body, tags=["标签一"], media=[IMAGE])
    )
    assert not over.ok and over.word_count["body"] == 995 + 2 + 5


def test_landscape_images_on_xiaohongshu_only_warn() -> None:
    wide = MediaItem("image", width=1920, height=1080)
    result = validate("xiaohongshu", VariantDraft("dynamic", title="t", body="x", media=[wide]))
    assert result.ok and rules_hit(result) == {"media_ratio": "warn"}
    assert result.issues[0].path == "media[0]"


def test_x_counts_weighted_and_checks_each_thread_item() -> None:
    ok = validate("x", VariantDraft("dynamic", body="中" * 140))
    assert ok.ok and ok.word_count["body"] == 280
    over = validate("x", VariantDraft("dynamic", body="中" * 141))
    assert rules_hit(over)["body_length"] == "block"
    thread = validate("x", VariantDraft("dynamic", body="1/", thread=["ok", "中" * 141]))
    issue = next(i for i in thread.issues if i.rule == "thread_length")
    assert issue.level == "block" and issue.path == "thread[1]"


def test_x_tags_are_counted_and_more_than_two_warn() -> None:
    result = validate("x", VariantDraft("dynamic", body="hi", tags=["a", "b", "c"]))
    assert result.ok and rules_hit(result) == {"tag_count": "warn"}
    assert result.word_count["body"] == len("hi\n\n#a #b #c")


def test_bilibili_video_needs_a_video_and_a_cover() -> None:
    video = MediaItem("video", role="video", width=1920, height=1080)
    cover = MediaItem("image", role="cover", width=1920, height=1080)
    missing = validate("bilibili", VariantDraft("video", title="标题", body="简介"))
    assert {"media_min", "cover_required"} <= set(rules_hit(missing))
    good = validate(
        "bilibili", VariantDraft("video", title="标题", body="简介", tags=["a"] * 3, media=[video, cover])
    )
    assert good.ok and good.issues == []
    an_image = validate("bilibili", VariantDraft("video", title="标题", body="简介", media=[IMAGE, cover]))
    assert rules_hit(an_image)["media_kind"] == "block"
    square_cover = MediaItem("image", role="cover", width=1000, height=1000)
    hint = validate("bilibili", VariantDraft("video", title="标题", body="简介", media=[video, square_cover]))
    assert hint.ok and rules_hit(hint) == {"cover_ratio": "warn"}


def test_unverified_limits_are_not_checked() -> None:
    article = VariantDraft("article", title="很长的标题" * 30, body="# 正文\n\n" + "字" * 20000)
    assert validate("bilibili", article).ok


def test_zhihu_length_advice_is_only_a_hint() -> None:
    short = validate("zhihu", VariantDraft("article", title="标题", body="短"))
    assert short.ok and rules_hit(short) == {"body_recommended": "info"}


def test_unsupported_content_types_and_platforms_block() -> None:
    result = validate("zhihu", VariantDraft("video", title="t", body="x"))
    assert not result.ok and result.issues[0].rule == "content_type"
    assert result.issues[0].params["supported"] == ["article"]
    assert validate("myspace", VariantDraft("dynamic", body="x")).issues[0].rule == "platform"


def test_empty_posts_and_threads_where_none_exist_block() -> None:
    assert rules_hit(validate("x", VariantDraft("dynamic")))["body_required"] == "block"
    assert (
        rules_hit(validate("zhihu", VariantDraft("article", title="t", body="x", thread=["y"])))[
            "thread_unsupported"
        ]
        == "block"
    )


def test_word_lists_are_hints_with_offsets() -> None:
    draft = VariantDraft("dynamic", body="这是广告，也是AD合作", media=[IMAGE], title="t")
    result = validate("xiaohongshu", draft, sensitive_terms=["ad"], commercial_terms=["广告", "合作"])
    assert result.ok
    hits = [(i.rule, i.params["term"]) for i in result.issues]
    assert hits == [("sensitive_word", "ad"), ("commercial_word", "广告"), ("commercial_word", "合作")]
    assert find_terms("Ad ad AD", ["ad"]) == [("ad", 0), ("ad", 3), ("ad", 6)]


# --- the endpoint --------------------------------------------------------------------------------


def test_platforms_endpoint_needs_read_and_lists_rules(db: Database, tmp_path: Path) -> None:
    with db.session() as session:
        user = identity.create_user(
            session, username="mel", email="m@example.com", password="x" * 12, display_name=""
        )
        session.flush()
        created = identity.create_token(
            session,
            Actor.human(user.id, "member"),
            name="agent",
            scopes=["read"],
            expires_at=None,
            allow_agent_submit=False,
        )
        session.commit()
    app = create_app(Settings(run_worker=False, data_dir=tmp_path), db)
    with TestClient(app, base_url="http://127.0.0.1:8010") as client:
        assert client.get("/api/v1/platforms").status_code == 401
        response = client.get("/api/v1/platforms", headers={"Authorization": f"Bearer {created.secret}"})
    assert response.status_code == 200
    by_code = {p["code"]: p for p in response.json()}
    assert set(by_code) == {"xiaohongshu", "x", "bilibili", "zhihu"}
    xhs = by_code["xiaohongshu"]["content_types"]["dynamic"]
    assert (xhs["title_max"], xhs["media_max"], xhs["tag_syntax"], xhs["media_ratio_hint"]) == (
        20,
        18,
        "hash_wrapped",
        ["3:4"],
    )
    assert by_code["x"]["content_types"]["dynamic"]["body_counter"] == "x_weighted"
    assert by_code["bilibili"]["content_types"]["article"]["title_max"] is None
    # Per content type, not per platform (docs/02 §4).
    assert "extension_fills" not in by_code["x"]
    assert by_code["bilibili"]["content_types"]["video"]["extension_fills"] == [
        "body",
        "media",
        "tags",
        "title",
    ]


# --- review fixes --------------------------------------------------------------------------------


def test_word_list_hits_point_into_the_right_field() -> None:
    draft = VariantDraft("dynamic", title="广告测试", body="正文里的合作", media=[IMAGE], thread=())
    result = validate("xiaohongshu", draft, commercial_terms=["广告", "合作"])
    hits = [(i.path, i.params["term"], i.params["offset"]) for i in result.issues]
    assert hits == [("title", "广告", 0), ("body", "合作", 4)]
    x = validate(
        "x", VariantDraft("dynamic", body="hi", thread=["no", "广告 here"]), sensitive_terms=["广告"]
    )
    assert [(i.path, i.params["offset"]) for i in x.issues] == [("thread[1]", 0)]


@pytest.mark.parametrize("bad", ["open source", "a#b", "全角　空格"])
def test_hashtags_with_spaces_or_hashes_block_on_in_body_platforms(bad: str) -> None:
    result = validate("x", VariantDraft("dynamic", body="hi", tags=[bad]))
    assert rules_hit(result)["tag_invalid"] == "block"
    listed = validate("bilibili", VariantDraft("video", title="t", body="x", tags=[bad]))
    assert "tag_invalid" not in rules_hit(listed)  # a tag field takes any text


def test_duplicate_tags_render_and_count_once() -> None:
    assert render_tags(["AI", "#ai#", "开源", "#开源"], "hash") == "#AI #开源"
    result = validate("x", VariantDraft("dynamic", body="hi", tags=["a", "A", "b"]))
    assert result.ok and result.issues == []
    assert result.word_count["body"] == len("hi\n\n#a #b")


def test_tags_already_in_the_body_are_not_appended_again() -> None:
    assert (
        compose_body("写在正文里 #开源#", ["开源", "效率"], "hash_wrapped") == "写在正文里 #开源#\n\n#效率#"
    )
    assert compose_body("all in #a #b", ["a", "b"], "hash") == "all in #a #b"


def test_platform_capabilities_are_hashable() -> None:
    assert len({p: p.code for p in PLATFORMS.values()}) == 4
