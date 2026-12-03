"""Contents, variants, validation, review and word lists (docs/05 §2–§3, docs/03 §5.2) — both databases."""

import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_identity import BASE, _client, actions, add_user, bearer, csrf, login, make_token

from banyan.db.base import Database
from banyan.errors import ApiError


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def png(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "teal").save(buffer, "PNG")
    return buffer.getvalue()


def image(client: TestClient, width: int = 300, height: int = 400) -> str:
    response = client.post(
        "/api/v1/materials",
        files={"file": (f"{width}x{height}.png", png(width, height))},
        headers=csrf(client),
    )
    assert response.status_code in (200, 201), response.text
    material_id: str = response.json()["material"]["id"]
    return material_id


def create(client: TestClient, **body: Any) -> Any:
    body.setdefault("content_type", "dynamic")
    response = client.post("/api/v1/contents", json=body, headers=csrf(client))
    assert response.status_code == 201, response.text
    return response.json()


def put(client: TestClient, content_id: str, platform: str, version: int | str | None, **body: Any) -> Any:
    headers = csrf(client)
    if version is not None:
        headers["If-Match"] = str(version)
    return client.put(f"/api/v1/contents/{content_id}/variants/{platform}", json=body, headers=headers)


def approve(client: TestClient, content_id: str, platform: str, version: int, **headers: str) -> Any:
    return client.post(
        f"/api/v1/contents/{content_id}/variants/{platform}/approve",
        headers={**csrf(client), "If-Match": str(version), **headers},
    )


def rules(validation: dict[str, Any]) -> list[str]:
    return [i["rule"] for i in validation["issues"]]


# --- contents ------------------------------------------------------------------------------------


def test_creating_content_makes_an_empty_variant_per_platform(client: TestClient, db: Database) -> None:
    content = create(
        client, title=" 开源工具 ", topics=["#AI", "ai", "效率"], platforms=["xiaohongshu", "x", "x"]
    )
    assert (content["title"], content["topics"], content["status"]) == ("开源工具", ["AI", "效率"], "draft")
    assert [(v["platform_code"], v["status"], v["version"]) for v in content["variants"]] == [
        ("x", "empty", 0),
        ("xiaohongshu", "empty", 0),
    ]
    refused = client.post(
        "/api/v1/contents", json={"content_type": "article", "platforms": ["x"]}, headers=csrf(client)
    )
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "UNSUPPORTED_CONTENT_TYPE"
    unknown = client.post(
        "/api/v1/contents", json={"content_type": "dynamic", "platforms": ["myspace"]}, headers=csrf(client)
    )
    assert unknown.json()["error"]["code"] == "UNKNOWN_PLATFORM"
    assert "content.created" in actions(db)


def test_listing_filtering_archiving_and_deleting(client: TestClient) -> None:
    a = create(client, title="Alpha 笔记", platforms=["x"])
    b = create(client, title="beta", content_type="article", body_md="讲 Alpha 的长文", platforms=["zhihu"])
    h = csrf(client)

    def titles(**params: Any) -> list[str]:
        return [c["title"] for c in client.get("/api/v1/contents", params=params).json()["items"]]

    assert titles() == ["beta", "Alpha 笔记"]  # most recently updated first
    assert titles(platform="zhihu") == ["beta"]
    assert titles(content_type="dynamic") == ["Alpha 笔记"]
    assert titles(q="alpha") == ["beta", "Alpha 笔记"]  # title or body, any case
    listed = client.get("/api/v1/contents", params={"platform": "x"}).json()["items"][0]
    assert listed["variants"] == [
        {
            "platform_code": "x",
            "status": "empty",
            "version": 0,
            "validation_ok": False,
            "agent_modified": False,
        }
    ]

    archived = client.patch(f"/api/v1/contents/{a['id']}", json={"status": "archived"}, headers=h).json()
    assert archived["status"] == "archived"
    assert titles(status="archived") == ["Alpha 笔记"]
    restored = client.patch(f"/api/v1/contents/{a['id']}", json={"status": "published"}, headers=h).json()
    assert restored["status"] == "draft"  # never published, so restoring gives a draft

    assert client.delete(f"/api/v1/contents/{b['id']}", headers=h).status_code == 204
    assert client.get(f"/api/v1/contents/{b['id']}").status_code == 404
    assert titles() == ["Alpha 笔记"]


# --- writing variants ----------------------------------------------------------------------------


def test_variant_writes_are_versioned_and_validated(client: TestClient) -> None:
    content = create(client, platforms=["x"])
    cid = content["id"]
    missing = put(client, cid, "x", None, body="hi")
    assert missing.status_code == 428 and missing.json()["error"]["code"] == "PRECONDITION_REQUIRED"
    assert put(client, cid, "x", "abc", body="hi").json()["error"]["code"] == "INVALID_IF_MATCH"

    first = put(client, cid, "x", 0, body="Hello 世界", tags=["#Banyan", "开源"])
    assert first.status_code == 200, first.text
    v = first.json()
    assert (v["status"], v["version"], v["validation_ok"], first.headers["etag"]) == ("valid", 1, True, '"1"')
    assert v["tags"] == ["Banyan", "开源"]
    assert v["rendered_body"] == "Hello 世界\n\n#Banyan #开源"
    assert v["word_count"] == {"title": 0, "body": len("Hello ") + 4 + 2 + len("#Banyan #开源") + 2}

    stale = put(client, cid, "x", 0, body="overwrite")
    assert stale.status_code == 409 and stale.json()["error"] == {
        "code": "VERSION_CONFLICT",
        "message": "The variant changed since you loaded it; reload and apply your edit again",
        "details": {"current_version": 1},
    }
    too_long = put(client, cid, "x", '"1"', body="中" * 141).json()
    assert (too_long["status"], too_long["version"], too_long["validation_ok"]) == ("draft", 2, False)
    issue = too_long["validation"]["issues"][0]
    assert (issue["level"], issue["rule"], issue["path"], issue["params"]["actual"]) == (
        "block",
        "body_length",
        "body",
        282,
    )
    weak_etag = put(client, cid, "x", 'W/"2"', body="ok", extra={"thread": ["second", "x" * 281]}).json()
    assert rules(weak_etag["validation"]) == ["thread_length"]
    bad_thread = put(client, cid, "x", 3, body="ok", extra={"thread": "not a list"})
    assert bad_thread.status_code == 422 and bad_thread.json()["error"]["code"] == "INVALID_THREAD"


def test_platforms_are_added_by_a_first_write_and_removed_with_their_version(client: TestClient) -> None:
    cid = create(client)["id"]
    assert put(client, cid, "x", 1, body="hi").json()["error"]["code"] == "VERSION_CONFLICT"
    added = put(client, cid, "x", 0, body="hi")
    assert added.status_code == 200 and added.json()["version"] == 1
    assert put(client, cid, "zhihu", 0, body="hi").json()["error"]["code"] == "UNSUPPORTED_CONTENT_TYPE"
    h = csrf(client)
    url = f"/api/v1/contents/{cid}/variants/x"
    assert client.delete(url, headers={**h, "If-Match": "0"}).status_code == 409
    assert client.delete(url, headers={**h, "If-Match": "1"}).status_code == 204
    assert client.get(url).status_code == 404
    assert put(client, cid, "x", 0, body="again").json()["version"] == 1


def test_media_attachments(client: TestClient, db: Database, tmp_path: Path) -> None:
    cid = create(client, platforms=["xiaohongshu"])["id"]
    portrait, square = image(client, 300, 400), image(client, 500, 500)
    no_image = put(client, cid, "xiaohongshu", 0, title="标题", body="正文").json()
    assert rules(no_image["validation"]) == ["media_min"]

    media = [{"material_id": portrait}, {"material_id": square, "role": "inline"}]
    v = put(client, cid, "xiaohongshu", 1, title="标题", body="正文", tags=["开源"], media=media).json()
    assert v["status"] == "valid" and v["rendered_body"] == "正文\n\n#开源#"
    assert [(m["material_id"], m["position"], m["width"]) for m in v["media"]] == [
        (portrait, 0, 300),
        (square, 1, 500),
    ]
    assert [(i["rule"], i["path"]) for i in v["validation"]["issues"]] == [("media_ratio", "media[1]")]
    # rewriting replaces the attachments, including the same material at the same position
    again = put(
        client, cid, "xiaohongshu", 2, title="标题", body="正文", media=[{"material_id": portrait}]
    ).json()
    assert [m["material_id"] for m in again["media"]] == [portrait]

    note = client.post(
        "/api/v1/materials/text", json={"kind": "note", "body": "x"}, headers=csrf(client)
    ).json()
    text_media = put(client, cid, "xiaohongshu", 3, title="t", body="b", media=[{"material_id": note["id"]}])
    assert text_media.status_code == 422 and text_media.json()["error"]["code"] == "INVALID_MEDIA"

    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        theirs = image(bob, 10, 10)
    stolen = put(client, cid, "xiaohongshu", 3, title="t", body="b", media=[{"material_id": theirs}])
    assert stolen.status_code == 422 and stolen.json()["error"]["code"] == "INVALID_MEDIA"


# --- review --------------------------------------------------------------------------------------


def test_only_people_approve_and_only_what_they_saw(client: TestClient, db: Database) -> None:
    cid = create(client, platforms=["x"])["id"]
    secret = make_token(client, ["read", "write"])
    with TestClient(client.app, base_url=BASE) as agent:
        written = agent.put(
            f"/api/v1/contents/{cid}/variants/x",
            json={"body": "drafted by an agent"},
            headers={**bearer(secret), "If-Match": "0"},
        ).json()
        assert written["agent_modified_at"] is not None and written["status"] == "valid"
        refused = agent.post(
            f"/api/v1/contents/{cid}/variants/x/approve", headers={**bearer(secret), "If-Match": "1"}
        )
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "HUMAN_ONLY"
        assert (
            agent.post(f"/api/v1/contents/{cid}/variants/x/unapprove", headers=bearer(secret)).status_code
            == 403
        )

    assert approve(client, cid, "x", 0).json()["error"]["code"] == "VERSION_CONFLICT"
    approved = approve(client, cid, "x", 1)
    assert approved.status_code == 200, approved.text
    a = approved.json()
    assert (a["status"], a["version"], a["agent_modified_at"]) == ("approved", 1, None)
    assert a["approved_by"] is not None and a["approved_at"] is not None
    assert approve(client, cid, "x", 1).json()["status"] == "approved"  # idempotent

    # any write, even by a person, sends it back for review
    edited = put(client, cid, "x", 1, body="edited").json()
    assert (edited["status"], edited["approved_by"], edited["version"]) == ("valid", None, 2)
    approve(client, cid, "x", 2)
    unapproved = client.post(f"/api/v1/contents/{cid}/variants/x/unapprove", headers=csrf(client)).json()
    assert (unapproved["status"], unapproved["approved_at"]) == ("valid", None)

    put(client, cid, "x", 2, body="中" * 200)
    blocked = approve(client, cid, "x", 3)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "VARIANT_NOT_VALID"
    log = actions(db)
    assert log.count("variant.approved") == 2 and "variant.unapproved" in log


def test_approval_rechecks_attached_media(client: TestClient) -> None:
    cid = create(client, platforms=["xiaohongshu"])["id"]
    material = image(client)
    put(client, cid, "xiaohongshu", 0, title="t", body="b", media=[{"material_id": material}])
    client.delete(f"/api/v1/materials/{material}", headers=csrf(client))
    stale = approve(client, cid, "xiaohongshu", 1)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VARIANT_NOT_VALID"
    assert rules(stale.json()["error"]["details"])[:2] == ["media_missing", "media_min"]
    # the content type can still change; the variant shows what to fix
    h = csrf(client)
    changed = client.patch(f"/api/v1/contents/{cid}", json={"content_type": "video"}, headers=h)
    assert changed.status_code == 200, changed.text
    assert rules(changed.json()["variants"][0]["validation"])[0] == "media_missing"
    stored = client.post(f"/api/v1/contents/{cid}/variants/xiaohongshu/validate", headers=h).json()
    assert stored["ok"] is False and rules(stored)[0] == "media_missing"


def test_review_fixes(client: TestClient, db: Database) -> None:
    from banyan.services import contents, wordlists

    cid = create(client, platforms=["x"])["id"]
    put(client, cid, "x", 0, body="全网最好")
    # approving stores the fresh validation: a word listed after the write now shows
    client.put("/api/v1/wordlists/sensitive", json={"terms": ["最好"]}, headers=csrf(client))
    approved = approve(client, cid, "x", 1).json()
    assert rules(approved["validation"]) == ["sensitive_word"]
    # a stale writer hears about the conflict before any complaint about its input
    stale = put(client, cid, "x", 0, body="x", extra={"thread": "bad"})
    assert stale.json()["error"]["code"] == "VERSION_CONFLICT"

    with db.session() as session:
        from sqlalchemy import select

        from banyan.actors import Actor
        from banyan.models import User

        user = session.scalars(select(User)).first()
        assert user is not None
        actor = Actor.human(user.id, user.role)
        with pytest.raises(ApiError) as bad_type:
            contents.create_content(session, actor, content_type="reel")
        assert bad_type.value.code == "INVALID_CONTENT_TYPE"
        assert wordlists.normalise(["a", "A", " a "]) == ["a"]


def test_changing_the_content_type_revalidates_and_clears_approvals(client: TestClient) -> None:
    h = csrf(client)
    cid = create(client, content_type="article", platforms=["zhihu", "bilibili"])["id"]
    put(client, cid, "zhihu", 0, title="标题", body="正文")
    approve(client, cid, "zhihu", 1)
    to_dynamic = client.patch(f"/api/v1/contents/{cid}", json={"content_type": "dynamic"}, headers=h)
    assert to_dynamic.status_code == 422 and to_dynamic.json()["error"]["code"] == "UNSUPPORTED_CONTENT_TYPE"

    client.delete(f"/api/v1/contents/{cid}/variants/zhihu", headers={**h, "If-Match": "1"})
    put(client, cid, "bilibili", 0, title="标题", body="正文")
    approve(client, cid, "bilibili", 1)
    video = client.patch(f"/api/v1/contents/{cid}", json={"content_type": "video"}, headers=h).json()
    (bili,) = video["variants"]
    assert (bili["status"], bili["version"], bili["approved_by"]) == ("draft", 2, None)
    assert {"media_min", "cover_required"} <= set(rules(bili["validation"]))


# --- validation without writing, word lists ------------------------------------------------------


def test_validate_checks_stored_or_unsaved_drafts_without_writing(client: TestClient) -> None:
    cid = create(client)["id"]
    assert client.post(f"/api/v1/contents/{cid}/variants/x/validate", headers=csrf(client)).status_code == 404
    put(client, cid, "x", 0, body="stored")
    stored = client.post(f"/api/v1/contents/{cid}/variants/x/validate", headers=csrf(client)).json()
    assert stored["ok"] is True
    reader = make_token(client, ["read"])
    with TestClient(client.app, base_url=BASE) as agent:
        draft = agent.post(
            f"/api/v1/contents/{cid}/variants/x/validate", json={"body": "中" * 141}, headers=bearer(reader)
        ).json()
        assert (draft["ok"], rules(draft)) == (False, ["body_length"])
        refused = agent.put(
            f"/api/v1/contents/{cid}/variants/x",
            json={"body": "x"},
            headers={**bearer(reader), "If-Match": "1"},
        )
        assert refused.status_code == 403
    assert client.get(f"/api/v1/contents/{cid}/variants/x").json()["version"] == 1


def test_word_lists_feed_validation_hints(client: TestClient, db: Database) -> None:
    h = csrf(client)
    assert client.get("/api/v1/wordlists/sensitive").json() == {"name": "sensitive", "terms": []}
    saved = client.put(
        "/api/v1/wordlists/sensitive", json={"terms": [" 最好 ", "最好", "", "第一"]}, headers=h
    ).json()
    assert saved == {"name": "sensitive", "terms": ["最好", "第一"]}
    client.put("/api/v1/wordlists/commercial", json={"terms": ["合作"]}, headers=h)
    assert client.get("/api/v1/wordlists/sensitive").json()["terms"] == ["最好", "第一"]
    assert client.get("/api/v1/wordlists/other").status_code == 422

    cid = create(client, platforms=["x"])["id"]
    v = put(client, cid, "x", 0, body="全网最好的合作").json()
    assert v["status"] == "valid"  # hints never block
    hits = [(i["rule"], i["path"], i["params"]["offset"]) for i in v["validation"]["issues"]]
    assert hits == [("sensitive_word", "body", 2), ("commercial_word", "body", 5)]
    too_long = client.put("/api/v1/wordlists/sensitive", json={"terms": ["x" * 101]}, headers=h)
    assert too_long.json()["error"]["code"] == "TERM_TOO_LONG"
    assert "wordlist.replaced" in actions(db)


def test_contents_are_private(client: TestClient, db: Database, tmp_path: Path) -> None:
    cid = create(client, platforms=["x"])["id"]
    put(client, cid, "x", 0, body="mine")
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get(f"/api/v1/contents/{cid}").status_code == 404
        assert bob.get("/api/v1/contents").json()["total"] == 0
        assert put(bob, cid, "x", 1, body="theirs").status_code == 404
        assert approve(bob, cid, "x", 1).status_code == 404


# --- what the editor needed (PR #15 notes) -------------------------------------------------------


def test_validate_returns_the_count_and_the_rendered_body(client: TestClient) -> None:
    cid = create(client, platforms=["xiaohongshu"])["id"]
    checked = client.post(
        f"/api/v1/contents/{cid}/variants/xiaohongshu/validate",
        json={"title": "标题", "body": "正文", "tags": ["开源"]},
        headers=csrf(client),
    ).json()
    assert checked["rendered_body"] == "正文\n\n#开源#"
    assert checked["word_count"] == {"title": 2, "body": len("正文\n\n#开源#")}


def test_media_issues_point_at_the_item_in_the_whole_list(client: TestClient) -> None:
    cid = create(client, platforms=["xiaohongshu"])["id"]
    cover = image(client, 300, 400)
    clip = client.post(
        "/api/v1/materials",
        files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2")},
        headers=csrf(client),
    ).json()["material"]["id"]
    media = [{"material_id": cover, "role": "cover"}, {"material_id": cover}, {"material_id": clip}]
    checked = client.post(
        f"/api/v1/contents/{cid}/variants/xiaohongshu/validate",
        json={"title": "t", "body": "b", "media": media},
        headers=csrf(client),
    ).json()
    wrong = [i for i in checked["issues"] if i["rule"] == "media_kind"]
    assert [(i["path"], i["params"]) for i in wrong] == [
        ("media[2]", {"allowed": ["image"], "kind": "video"})
    ]


def test_writing_nothing_leaves_the_variant_empty(client: TestClient) -> None:
    cid = create(client)["id"]
    added = put(client, cid, "x", 0).json()  # a platform added from the editor, nothing typed yet
    assert (added["status"], added["version"], added["validation"]) == ("empty", 1, None)
    filled = put(client, cid, "x", 1, body="hi").json()
    assert filled["status"] == "valid"
    cleared = put(client, cid, "x", 2).json()
    assert cleared["status"] == "empty"
    no_posts = put(client, cid, "x", 3, extra={"thread": []}).json()
    assert no_posts["status"] == "empty"  # an empty thread holds nothing either
