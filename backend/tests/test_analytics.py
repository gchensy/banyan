"""Post metrics, the cross-platform comparison, the overview and the export (docs/06) — both databases."""

import csv
import io
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from test_identity import BASE, _client, actions, add_user, bearer, csrf, login, make_token
from test_publishing import account, approved_content, publish, run_jobs, target_of

from banyan.clock import utcnow
from banyan.db.base import Database
from banyan.models import Account
from banyan.services.metrics import window_for


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def published(
    client: TestClient, db: Database, cid: str, platform: str, key: str, when: datetime | None = None
) -> str:
    """Publish a content to one platform through the manual channel and paste the link back."""
    job = publish(client, {"content_id": cid, "targets": [{"platform": platform}]}, key=key).json()
    run_jobs(db)
    tid: str = target_of(client, job["id"])["id"]
    body: dict[str, Any] = {"post_url": f"https://example.com/{platform}/{key}"}
    if when is not None:
        body["published_at"] = when.isoformat()
    done = client.post(f"/api/v1/publish-targets/{tid}/manual-done", json=body, headers=csrf(client))
    assert done.status_code == 200, done.text
    return tid


def record(client: TestClient, tid: str, **body: Any) -> Any:
    if isinstance(body.get("captured_at"), datetime):
        body["captured_at"] = body["captured_at"].isoformat()
    return client.post(f"/api/v1/posts/{tid}/metrics", json=body, headers=csrf(client))


def two_platform_content(client: TestClient, title: str = "开源周报") -> str:
    h = csrf(client)
    cid: str = client.post(
        "/api/v1/contents",
        json={"content_type": "dynamic", "title": title, "platforms": ["x", "bilibili"]},
        headers=h,
    ).json()["id"]
    for platform in ("x", "bilibili"):
        client.put(
            f"/api/v1/contents/{cid}/variants/{platform}",
            json={"body": f"{title} {platform}"},
            headers={**h, "If-Match": "0"},
        )
        client.post(f"/api/v1/contents/{cid}/variants/{platform}/approve", headers={**h, "If-Match": "1"})
    return cid


# --- windows -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("elapsed", "kind"),
    [
        (timedelta(hours=23), "custom"),
        (timedelta(hours=24), "d1"),
        (timedelta(hours=36), "d1"),
        (timedelta(hours=37), "custom"),
        (timedelta(days=7, hours=6), "d7"),
        (timedelta(days=8, minutes=1), "custom"),
        (timedelta(days=32), "d30"),
        (timedelta(days=40), "custom"),
    ],
)
def test_the_window_follows_the_time_since_publishing(elapsed: timedelta, kind: str) -> None:
    published_at = datetime(2026, 12, 1, 12)
    assert window_for(published_at, published_at + elapsed) == kind


# --- recording -----------------------------------------------------------------------------------


def test_recording_metrics_by_hand(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    ten_days_ago = utcnow() - timedelta(days=10)
    tid = published(client, db, cid, "x", "a", ten_days_ago)

    d1 = record(client, tid, views=100, likes=5, captured_at=ten_days_ago + timedelta(hours=30))
    assert d1.status_code == 201, d1.text
    assert (d1.json()["window_kind"], d1.json()["source"], d1.json()["comments"]) == ("d1", "manual", None)
    d7 = record(
        client, tid, views=900, likes=40, comments=4, captured_at=ten_days_ago + timedelta(days=7, hours=2)
    )
    assert d7.json()["window_kind"] == "d7"
    late = record(client, tid, views=1000)  # now = day 10: past the D+7 tolerance
    assert late.json()["window_kind"] == "custom"

    assert record(client, tid).json()["error"]["code"] == "NO_METRICS"
    assert record(client, tid, views=-1).status_code == 422
    early = record(client, tid, views=1, captured_at=ten_days_ago - timedelta(hours=1))
    assert early.json()["error"]["code"] == "CAPTURED_BEFORE_PUBLISH"
    future = record(client, tid, views=1, captured_at=utcnow() + timedelta(hours=1))
    assert future.json()["error"]["code"] == "CAPTURED_IN_FUTURE"

    listed = client.get(f"/api/v1/posts/{tid}/metrics").json()
    assert [s["window_kind"] for s in listed] == ["d1", "d7", "custom"]
    gone = client.delete(f"/api/v1/posts/{tid}/metrics/{late.json()['id']}", headers=csrf(client))
    assert gone.status_code == 204
    assert len(client.get(f"/api/v1/posts/{tid}/metrics").json()) == 2
    assert {"metrics.recorded", "metrics.deleted"} <= set(actions(db))

    # an agent may enter numbers too (they are shown as manual either way)
    secret = make_token(client, ["read", "write"])
    with TestClient(client.app, base_url=BASE) as agent:
        by_agent = agent.post(f"/api/v1/posts/{tid}/metrics", json={"views": 1200}, headers=bearer(secret))
        assert by_agent.status_code == 201


def test_numbers_only_for_published_posts(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]}).json()
    run_jobs(db)
    tid = target_of(client, job["id"])["id"]  # awaiting_manual, not published yet
    refused = record(client, tid, views=10)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "NOT_PUBLISHED"


# --- one content across platforms ----------------------------------------------------------------


def test_content_performance_compares_rates_not_raw_counts(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    account(client, "bilibili", "ana-b")
    cid = two_platform_content(client)
    eight_days_ago = utcnow() - timedelta(days=8)
    x = published(client, db, cid, "x", "x", eight_days_ago)
    bili = published(client, db, cid, "bilibili", "b", eight_days_ago)
    at_d7 = eight_days_ago + timedelta(days=7, hours=1)
    record(client, x, views=1000, likes=50, comments=10, captured_at=at_d7)
    record(client, bili, views=500, likes=40, comments=5, shares=5, saves=10, captured_at=at_d7)
    record(client, x, views=3000, likes=60)  # a later, custom reading: not what D+7 shows

    perf = client.get(f"/api/v1/analytics/contents/{cid}/performance").json()
    assert perf["window"] == "d7" and len(perf["rows"]) == 2
    rows = {r["platform_code"]: r for r in perf["rows"]}
    assert rows["x"]["metrics"]["er"] == pytest.approx(0.06) and rows["x"]["metrics"]["partial"] is True
    assert (
        rows["bilibili"]["metrics"]["er"] == pytest.approx(0.12)
        and rows["bilibili"]["metrics"]["partial"] is False
    )
    assert rows["bilibili"]["metrics"]["save_rate"] == pytest.approx(0.02)
    assert rows["x"]["metrics"]["save_rate"] is None  # unknown, not zero
    assert perf["best"]["er"] == bili and perf["best"]["save_rate"] is None  # one platform is no contest
    assert rows["x"]["snapshots"] == 2

    latest = client.get(f"/api/v1/analytics/contents/{cid}/performance", params={"window": "latest"}).json()
    by_code = {r["platform_code"]: r for r in latest["rows"]}
    assert by_code["x"]["metrics"]["views"] == 3000 and by_code["x"]["metrics"]["window_kind"] == "custom"
    d1 = client.get(f"/api/v1/analytics/contents/{cid}/performance", params={"window": "d1"}).json()
    assert all(r["metrics"] is None for r in d1["rows"])


def test_no_views_no_rates(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    tid = published(client, db, cid, "x", "a")
    record(client, tid, likes=10, comments=2)
    row = client.get(f"/api/v1/analytics/contents/{cid}/performance", params={"window": "latest"}).json()[
        "rows"
    ][0]
    assert (row["metrics"]["er"], row["metrics"]["like_rate"], row["metrics"]["likes"]) == (None, None, 10)


# --- the overview --------------------------------------------------------------------------------


def test_overview_cards_and_todo(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    account(client, "bilibili", "ana-b")

    # seven older posts with D+7 numbers: ER 0.01 … 0.07
    for n in range(1, 8):
        cid = approved_content(client, body=f"旧帖 {n}")
        when = utcnow() - timedelta(days=9)
        tid = published(client, db, cid, "x", f"old{n}", when)
        record(client, tid, views=1000, likes=10 * n, captured_at=when + timedelta(days=7, hours=1))

    # this week: the same content on two platforms, numbers read just now
    fresh = two_platform_content(client, "本周新帖")
    x = published(client, db, fresh, "x", "fx")
    bili = published(client, db, fresh, "bilibili", "fb")
    record(client, x, views=100, likes=2)
    record(client, bili, views=100, likes=9)

    # one waiting for a manual post, and an expiring account
    waiting = approved_content(client, body="待发")
    publish(client, {"content_id": waiting, "targets": [{"platform": "x"}]}, key="waiting")
    run_jobs(db)
    b_account = client.get("/api/v1/accounts", params={"platform": "bilibili"}).json()["items"][0]["id"]
    with db.session() as session:
        session.execute(update(Account).where(Account.id == uuid.UUID(b_account)).values(status="expiring"))
        session.commit()

    o = client.get("/api/v1/analytics/overview").json()
    cards = o["cards"]
    assert cards["ranked_posts"] == 7
    assert [round(p["metrics"]["er"], 2) for p in cards["top"]] == [0.07, 0.06, 0.05, 0.04, 0.03]
    assert [round(p["metrics"]["er"], 2) for p in cards["bottom"]] == [0.01, 0.02]
    assert cards["best_platform"]["platform_code"] == "bilibili"
    assert cards["best_platform"]["medians"] == {"x": pytest.approx(0.02), "bilibili": pytest.approx(0.09)}
    assert (
        len(cards["cadence"]) == 4
        and cards["cadence"][-1]["posts"] == 2
        and cards["cadence"][-1]["contents"] == 1
    )
    assert sum(w["posts"] for w in cards["cadence"]) >= 2

    assert {p["platform_code"] for p in o["this_week"]} == {"x", "bilibili"}
    todo = o["todo"]
    assert [t["content_title"] for t in todo["publish_manually"]] == ["开源周报"]
    assert [a["status"] for a in todo["accounts"]] == ["expiring"]
    # the old posts are 9 days in: D+1 was missed (D+7 was entered), D+30 not due yet
    missed = {(m["target_id"], m["window_kind"]) for m in todo["metrics_missed"]}
    assert len([m for m in missed if m[1] == "d1"]) == 7 and not [m for m in missed if m[1] == "d7"]
    assert cards["metrics_due"] == 0  # this week's posts are under 24 hours old


def test_overview_without_data(client: TestClient) -> None:
    o = client.get("/api/v1/analytics/overview").json()
    assert o["cards"]["top"] == [] and o["cards"]["best_platform"] is None and o["this_week"] == []
    assert all(week["posts"] == 0 for week in o["cards"]["cadence"])
    assert o["todo"]["confirm"] == [] and o["todo"]["accounts"] == []


# --- export and privacy --------------------------------------------------------------------------


def test_csv_export(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    h = csrf(client)
    cid = approved_content(client)
    client.patch(f"/api/v1/contents/{cid}", json={"title": '=HYPERLINK("http://evil")'}, headers=h)
    when = utcnow() - timedelta(days=8)
    tid = published(client, db, cid, "x", "csv", when)
    record(client, tid, views=200, likes=20, captured_at=when + timedelta(days=7, hours=3))

    response = client.get("/api/v1/analytics/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    text = response.content.decode("utf-8")
    assert text.startswith("﻿")
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    assert len(rows) == 1
    row = rows[0]
    assert row["content_title"].startswith("'=")  # never a formula in a spreadsheet
    assert (row["platform"], row["latest_views"], row["d7_likes"], row["d7_er"]) == ("x", "200", "20", "0.1")
    assert row["latest_comments"] == ""


def test_metrics_are_private(client: TestClient, db: Database, tmp_path: Path) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    tid = published(client, db, cid, "x", "a")
    record(client, tid, views=10)
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get(f"/api/v1/posts/{tid}/metrics").status_code == 404
        assert record(bob, tid, views=99).status_code == 404
        assert bob.get(f"/api/v1/analytics/contents/{cid}/performance").status_code == 404
        overview = bob.get("/api/v1/analytics/overview").json()
        assert overview["this_week"] == [] and overview["cards"]["cadence"][-1]["posts"] == 0
        export = bob.get("/api/v1/analytics/export.csv").content.decode("utf-8")
        assert len(export.strip().splitlines()) == 1  # the header only


def test_old_gaps_leave_the_todo_list(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    published(client, db, cid, "x", "old", utcnow() - timedelta(days=60))
    todo = client.get("/api/v1/analytics/overview").json()["todo"]
    # D+1, D+7 and D+30 all closed more than two weeks ago: history, not a to-do
    assert todo["metrics_missed"] == [] and todo["metrics_due"] == []


def test_the_overview_says_its_timezone_and_links_posts_to_jobs(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    cid = approved_content(client)
    tid = published(client, db, cid, "x", "tz")
    o = client.get("/api/v1/analytics/overview").json()
    assert o["timezone"] == "Asia/Shanghai"
    assert (
        len(o["week_start_date"]) == 10
        and o["cards"]["cadence"][-1]["week_start_date"] == o["week_start_date"]
    )
    (post,) = o["this_week"]
    job_id = client.get(f"/api/v1/publish-targets/{tid}").json()["job_id"]
    assert post["job_id"] == job_id
