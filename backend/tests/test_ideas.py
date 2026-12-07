"""The ideas board, the benchmark library and seed-demo (docs/07 §7–§8, docs/10 §8) — both databases."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_identity import _client, actions, add_user, csrf, login
from test_publishing import account, publish, run_jobs, target_of

from banyan import demo
from banyan.config import Settings
from banyan.db.base import Database
from banyan.models import Idea, PostMetricSnapshot, PublishTarget


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def idea(client: TestClient, **body: Any) -> Any:
    response = client.post("/api/v1/ideas", json=body, headers=csrf(client))
    assert response.status_code == 201, response.text
    return response.json()


def bookmark(client: TestClient, **body: Any) -> Any:
    return client.post("/api/v1/bookmarks", json=body, headers=csrf(client))


# --- ideas ---------------------------------------------------------------------------------------


def test_ideas_board(client: TestClient, db: Database) -> None:
    h = csrf(client)
    low = idea(client, title="周报怎么写", topics=["#周报", "写作"], score=40)
    high = idea(client, title="一稿多发", topics=["写作"], score=82, note="母稿怎么写")
    unscored = idea(client, title="自托管复盘", topics=["自托管"])
    assert (high["status"], high["topics"]) == ("inbox", ["写作"])

    def titles(**params: Any) -> list[str]:
        return [i["title"] for i in client.get("/api/v1/ideas", params=params).json()["items"]]

    assert titles() == ["一稿多发", "周报怎么写", "自托管复盘"]  # best score first, unscored last
    assert titles(topic="#写作") == ["一稿多发", "周报怎么写"]
    assert titles(q="母稿") == ["一稿多发"]

    # any status, in any order: the board's columns are a usual path, not a rule
    moved = client.patch(
        f"/api/v1/ideas/{low['id']}", json={"status": "scheduled", "scheduled_for": "2026-12-20"}, headers=h
    )
    assert (moved.json()["status"], moved.json()["scheduled_for"]) == ("scheduled", "2026-12-20")
    assert titles(status="scheduled") == ["周报怎么写"]
    cleared = client.patch(f"/api/v1/ideas/{low['id']}", json={"score": None}, headers=h).json()
    assert cleared["score"] is None
    assert client.patch(f"/api/v1/ideas/{low['id']}", json={"score": 101}, headers=h).status_code == 422
    assert (
        client.patch(f"/api/v1/ideas/{low['id']}", json={"status": "someday"}, headers=h).status_code == 422
    )
    bad_link = client.post("/api/v1/ideas", json={"title": "x", "source_url": "ftp://x"}, headers=h)
    assert bad_link.json()["error"]["code"] == "INVALID_URL"

    assert client.delete(f"/api/v1/ideas/{unscored['id']}", headers=h).status_code == 204
    assert client.get(f"/api/v1/ideas/{unscored['id']}").status_code == 404
    assert {"idea.created", "idea.updated", "idea.deleted"} <= set(actions(db))


def test_from_idea_to_published_content(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    h = csrf(client)
    source = idea(client, title="一稿多发", note="先写母稿，再改四版", topics=["写作"], status="researching")
    made = client.post(
        f"/api/v1/ideas/{source['id']}/to-content",
        json={"content_type": "dynamic", "platforms": ["x"]},
        headers=h,
    )
    assert made.status_code == 201, made.text
    content = made.json()
    assert (content["title"], content["body_md"], content["topics"], content["idea_id"]) == (
        "一稿多发",
        "先写母稿，再改四版",
        ["写作"],
        source["id"],
    )
    assert [v["platform_code"] for v in content["variants"]] == ["x"]
    assert client.get(f"/api/v1/ideas/{source['id']}").json()["status"] == "writing"

    cid = content["id"]
    client.put(f"/api/v1/contents/{cid}/variants/x", json={"body": "hi"}, headers={**h, "If-Match": "0"})
    client.post(f"/api/v1/contents/{cid}/variants/x/approve", headers={**h, "If-Match": "1"})
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    tid = target_of(client, job["id"])["id"]
    client.post(
        f"/api/v1/publish-targets/{tid}/manual-done", json={"post_url": "https://x.com/a/1"}, headers=h
    )
    # the first successful publish closes the idea it came from
    assert client.get(f"/api/v1/ideas/{source['id']}").json()["status"] == "done"

    # deleting an idea keeps its content, unlinked
    client.delete(f"/api/v1/ideas/{source['id']}", headers=h)
    assert client.get(f"/api/v1/contents/{cid}").json()["idea_id"] is None


def test_a_dropped_idea_stays_dropped(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    h = csrf(client)
    source = idea(client, title="放弃的选题")
    cid = client.post(
        f"/api/v1/ideas/{source['id']}/to-content",
        json={"content_type": "dynamic", "platforms": ["x"]},
        headers=h,
    ).json()["id"]
    client.patch(f"/api/v1/ideas/{source['id']}", json={"status": "dropped"}, headers=h)
    client.put(f"/api/v1/contents/{cid}/variants/x", json={"body": "hi"}, headers={**h, "If-Match": "0"})
    client.post(f"/api/v1/contents/{cid}/variants/x/approve", headers={**h, "If-Match": "1"})
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    tid = target_of(client, job["id"])["id"]
    client.post(
        f"/api/v1/publish-targets/{tid}/manual-done", json={"post_url": "https://x.com/a/2"}, headers=h
    )
    assert client.get(f"/api/v1/ideas/{source['id']}").json()["status"] == "dropped"


# --- bookmarks -----------------------------------------------------------------------------------


def test_bookmarks(client: TestClient, db: Database) -> None:
    h = csrf(client)
    saved = bookmark(
        client,
        url="https://x.com/someone/status/1",
        platform_code="x",
        author="@someone",
        title="How I grew to 10k",
        excerpt="Start with the result…",
        metrics={"views": 120000, "likes": 2400},
        topics=["X", "写作"],
    )
    assert saved.status_code == 201, saved.text
    b = saved.json()
    assert (b["status"], b["metrics"]) == ("inbox", {"views": 120000, "likes": 2400})

    dup = bookmark(client, url="https://x.com/someone/status/1")
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "BOOKMARK_EXISTS"
    assert bookmark(client, url="not a link").json()["error"]["code"] == "INVALID_URL"
    assert (
        bookmark(client, url="https://a.example/1", platform_code="myspace").json()["error"]["code"]
        == "UNKNOWN_PLATFORM"
    )
    other = bookmark(client, url="https://www.douyin.com/video/1", platform_code="other", title="抖音的")
    assert other.status_code == 201  # platforms Banyan does not publish to are still worth studying
    long = bookmark(client, url="https://a.example/2", excerpt="字" * 2001)
    assert long.json()["error"]["code"] == "EXCERPT_TOO_LONG"
    assert bookmark(client, url="https://a.example/3", metrics={"views": -1}).status_code == 422

    # filling in the breakdown moves it to analyzed, for a person to look at
    analysed = client.patch(
        f"/api/v1/bookmarks/{b['id']}", json={"hook": "结果先行", "takeaway": "结论放第一句"}, headers=h
    ).json()
    assert analysed["status"] == "analyzed"

    def titles(**params: Any) -> list[str]:
        return [x["title"] for x in client.get("/api/v1/bookmarks", params=params).json()["items"]]

    assert titles(platform="x") == ["How I grew to 10k"]
    assert titles(q="结论") == ["How I grew to 10k"]
    assert titles(topic="写作") == ["How I grew to 10k"]
    assert titles(status="inbox") == ["抖音的"]

    made = client.post(f"/api/v1/bookmarks/{b['id']}/to-idea", headers=h)
    assert made.status_code == 201
    new_idea = made.json()
    assert (new_idea["title"], new_idea["source_url"], new_idea["topics"]) == (
        "How I grew to 10k",
        "https://x.com/someone/status/1",
        ["X", "写作"],
    )
    assert "Takeaway: 结论放第一句" in new_idea["note"]
    after = client.get(f"/api/v1/bookmarks/{b['id']}").json()
    assert (after["status"], after["idea_id"]) == ("adapted", new_idea["id"])
    again = client.post(f"/api/v1/bookmarks/{b['id']}/to-idea", headers=h).json()
    assert again["id"] == new_idea["id"]  # the same idea, not a second one

    client.delete(f"/api/v1/ideas/{new_idea['id']}", headers=h)
    assert client.get(f"/api/v1/bookmarks/{b['id']}").json()["idea_id"] is None
    assert client.delete(f"/api/v1/bookmarks/{b['id']}", headers=h).status_code == 204
    assert {"bookmark.created", "bookmark.updated", "bookmark.to_idea", "bookmark.deleted"} <= set(
        actions(db)
    )


def test_ideas_and_bookmarks_are_private(client: TestClient, db: Database, tmp_path: Path) -> None:
    mine = idea(client, title="mine")
    saved = bookmark(client, url="https://a.example/mine").json()
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get(f"/api/v1/ideas/{mine['id']}").status_code == 404
        assert bob.get("/api/v1/ideas").json()["total"] == 0
        assert bob.get(f"/api/v1/bookmarks/{saved['id']}").status_code == 404
        assert bob.post(f"/api/v1/bookmarks/{saved['id']}/to-idea", headers=csrf(bob)).status_code == 404
        # the same link is fine for someone else
        assert bookmark(bob, url="https://a.example/mine").status_code == 201


# --- seed-demo -----------------------------------------------------------------------------------


def test_seed_demo(db: Database, tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, run_worker=False)
    result = demo.seed(db, settings, "demo-password-123")
    assert result.counts == {
        "accounts": 4,
        "account_snapshots": 24,
        "materials": 7,
        "ideas": 10,
        "contents": 5,
        "published": 12,
        "bookmarks": 3,
    }
    with db.read_session() as session:
        states = dict(
            session.execute(select(PublishTarget.state, func.count()).group_by(PublishTarget.state)).all()
        )
        assert states == {"success": 12, "awaiting_manual": 1}
        windows = dict(
            session.execute(
                select(PostMetricSnapshot.window_kind, func.count()).group_by(PostMetricSnapshot.window_kind)
            ).all()
        )
        assert windows == {"d1": 12, "d7": 7}
        assert session.scalar(select(func.count()).select_from(Idea).where(Idea.status == "done")) == 3

    with pytest.raises(demo.AlreadySeeded):
        demo.seed(db, settings, "demo-password-123")

    # and the demo user sees it all through the API
    with _client(db, tmp_path) as c:
        signed_in = c.post("/api/v1/auth/login", json={"login": "demo", "password": "demo-password-123"})
        assert signed_in.status_code == 200
        overview = c.get("/api/v1/analytics/overview").json()
        assert [t["platform_code"] for t in overview["todo"]["publish_manually"]] == ["xiaohongshu"]
        assert overview["cards"]["ranked_posts"] == 7
        assert any(s["topic"] == "一稿多发" and s["content_count"] == 3 for s in overview["cards"]["series"])


def test_seed_demo_refuses_a_database_in_use(db: Database, tmp_path: Path) -> None:
    add_user(db, "real_admin", role="admin")
    settings = Settings(data_dir=tmp_path, run_worker=False)
    with pytest.raises(demo.NotEmpty):
        demo.seed(db, settings, "demo-password-123")
    assert demo.seed(db, settings, "demo-password-123", force=True).counts["contents"] == 5


def test_the_same_link_twice_at_once_is_one_bookmark(
    client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import false

    from banyan.actors import Actor
    from banyan.errors import ApiError
    from banyan.models import User
    from banyan.services import ideas as idea_service

    bookmark(client, url="https://a.example/race")
    # As if the other request committed between our duplicate check and our insert.
    monkeypatch.setattr(idea_service, "owned", lambda stmt, *_: stmt.where(false()))
    with db.session() as session:
        user = session.scalars(select(User).where(User.username == "ana")).one()
        with pytest.raises(ApiError) as raced:
            idea_service.create_bookmark(
                session, Actor.human(user.id, user.role), url="https://a.example/race"
            )
        assert raced.value.code == "BOOKMARK_EXISTS"


def test_contents_can_be_listed_by_whether_they_came_from_an_idea(client: TestClient) -> None:
    h = csrf(client)
    source = idea(client, title="从选题来的")
    client.post(f"/api/v1/ideas/{source['id']}/to-content", json={"content_type": "dynamic"}, headers=h)
    client.post("/api/v1/contents", json={"content_type": "dynamic", "title": "直接写的"}, headers=h)
    everything = client.get("/api/v1/contents").json()
    from_ideas = client.get("/api/v1/contents", params={"from_idea": True}).json()
    assert everything["total"] == 2
    assert [c["title"] for c in from_ideas["items"]] == ["从选题来的"]
