"""P3 Wave 4B tests: 5-dimension history analytics, private ETag cache headers, rule-based topic
suggestions, weekly reports + Markdown export + webhook + Monday idle-safe tick, and SQLite vs
PostgreSQL 18 ``seed-demo`` & analytics parity (docs/06, docs/09 §2 & §6, docs/12 §1 & §5)."""

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_analytics import published, record
from test_identity import _client, actions, add_user, csrf, login
from test_publishing import account, publish, run_jobs

from banyan import demo, migrate
from banyan.actors import Actor
from banyan.clock import utcnow
from banyan.config import Settings
from banyan.db.base import Database
from banyan.flows import reports as report_flows
from banyan.models import (
    Account,
    AuditLog,
    Job,
    PostMetricSnapshot,
    Report,
    User,
    Webhook,
)
from banyan.services import account_analytics
from banyan.services import reports as report_service

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana", role="admin")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def _make_content(
    client: TestClient,
    *,
    title: str,
    content_type: str = "dynamic",
    topics: list[str] | None = None,
    variants: dict[str, dict[str, Any]],
) -> str:
    h = csrf(client)
    res = client.post(
        "/api/v1/contents",
        json={
            "content_type": content_type,
            "title": title,
            "topics": topics or [],
            "platforms": list(variants.keys()),
        },
        headers=h,
    )
    assert res.status_code == 201, res.text
    cid: str = res.json()["id"]
    for platform, spec in variants.items():
        put = client.put(
            f"/api/v1/contents/{cid}/variants/{platform}",
            json=spec,
            headers={**h, "If-Match": "0"},
        )
        assert put.status_code == 200, put.text
        app = client.post(
            f"/api/v1/contents/{cid}/variants/{platform}/approve",
            headers={**h, "If-Match": "1"},
        )
        assert app.status_code == 200, app.text
    return cid


def _insert_post_snapshot(
    db: Database,
    target_id: str,
    *,
    window_kind: str,
    captured_at: datetime,
    source: str,
    views: int | None = None,
    likes: int | None = None,
    comments: int | None = None,
    shares: int | None = None,
    saves: int | None = None,
) -> None:
    with db.session() as session:
        session.add(
            PostMetricSnapshot(
                target_id=uuid.UUID(target_id),
                window_kind=window_kind,
                captured_at=captured_at,
                views=views,
                likes=likes,
                comments=comments,
                shares=shares,
                saves=saves,
                source=source,
                raw={},
            )
        )
        session.commit()


# --- 1. 5-Dimension History Analytics & Top Posts ------------------------------------------------


def test_history_five_dimensions_trust_boxplots_series_format_and_missing_nulls(
    client: TestClient, db: Database
) -> None:
    account(client, "x", "ana-x")
    account(client, "bilibili", "ana-b")
    account(client, "zhihu", "ana-z")

    now = utcnow()
    # Three contents in topic "rust" (powers >=3 series!) and one content in topic "solo" (<3 -> no series)
    # Content 1: X thread + Bilibili dynamic, published 25 days ago
    c1 = _make_content(
        client,
        title="Rust Part 1",
        content_type="dynamic",
        topics=["rust", "systems"],
        variants={
            "x": {
                "body": "Rust thread 1",
                "tags": ["rust", "dev"],
                "extra": {"thread": ["Point 1", "Point 2"]},
            },
            "bilibili": {"body": "Rust bili 1", "tags": ["rust"]},
        },
    )
    t1_time = now - timedelta(days=25)
    t1_x = published(client, db, c1, "x", "c1-x", t1_time)
    t1_b = published(client, db, c1, "bilibili", "c1-b", t1_time)
    # Trust priority test: manual vs api in the SAME d7 window -> api MUST win!
    record(client, t1_x, views=1000, likes=10, captured_at=t1_time + timedelta(days=7, hours=1))
    _insert_post_snapshot(
        db,
        t1_x,
        window_kind="d7",
        captured_at=t1_time + timedelta(days=7, hours=2),
        source="api",
        views=1000,
        likes=40,  # ER = 0.04 (api wins over manual 0.01)
    )
    record(
        client, t1_x, views=2000, likes=100, captured_at=t1_time + timedelta(days=10)
    )  # custom/latest = 0.05
    record(client, t1_b, views=1000, likes=80, captured_at=t1_time + timedelta(days=7, hours=1))  # ER = 0.08

    # Content 2: plain X dynamic (empty thread -> NOT x_thread) + Bilibili dynamic, published 18 days ago
    c2 = _make_content(
        client,
        title="Rust Part 2",
        content_type="dynamic",
        topics=["rust"],
        variants={
            "x": {"body": "Rust plain 2", "tags": ["rust", "dev"], "extra": {"thread": []}},
            "bilibili": {"body": "Rust bili 2", "tags": ["rust"]},
        },
    )
    t2_time = now - timedelta(days=18)
    t2_x = published(client, db, c2, "x", "c2-x", t2_time)
    t2_b = published(client, db, c2, "bilibili", "c2-b", t2_time)
    record(client, t2_x, views=1000, likes=60, captured_at=t2_time + timedelta(days=7, hours=1))  # ER = 0.06
    record(client, t2_b, views=1000, likes=120, captured_at=t2_time + timedelta(days=7, hours=1))  # ER = 0.12

    # Content 3: X thread + Bilibili dynamic, published 11 days ago (with viral outlier on X!)
    c3 = _make_content(
        client,
        title="Rust Part 3",
        content_type="dynamic",
        topics=["rust"],
        variants={
            "x": {"body": "Rust thread 3", "tags": ["rust"], "extra": {"thread": ["Deep dive"]}},
            "bilibili": {"body": "Rust bili 3", "tags": ["rust"]},
        },
    )
    t3_time = now - timedelta(days=11)
    t3_x = published(client, db, c3, "x", "c3-x", t3_time)
    t3_b = published(client, db, c3, "bilibili", "c3-b", t3_time)
    # Viral X ER = 0.40 -> X valid ERs are [0.04, 0.06, 0.08, 0.40] once we add c4!
    record(client, t3_x, views=1000, likes=400, captured_at=t3_time + timedelta(days=7, hours=1))
    # Bilibili missing views -> ER MUST stay None (never 0) and excluded from boxplot!
    record(client, t3_b, likes=55, comments=5, captured_at=t3_time + timedelta(days=7, hours=1))

    # Content 4: X plain dynamic (ER 0.08) + Zhihu article (no snapshots at all -> totals stay None!)
    c4 = _make_content(
        client,
        title="Solo X",
        content_type="dynamic",
        topics=["solo"],
        variants={"x": {"body": "Solo post", "tags": ["solo"]}},
    )
    t4_time = now - timedelta(days=10)
    t4_x = published(client, db, c4, "x", "c4-x", t4_time)
    record(client, t4_x, views=1000, likes=80, captured_at=t4_time + timedelta(days=7, hours=1))  # ER = 0.08

    c5 = _make_content(
        client,
        title="Zhihu Unmeasured",
        content_type="article",
        topics=["solo"],
        variants={"zhihu": {"title": "Zhihu Article", "body": "Long article body", "tags": ["zhihu"]}},
    )
    published(client, db, c5, "zhihu", "c5-z", now - timedelta(days=9))

    resp = client.get("/api/v1/analytics/history")
    assert resp.status_code == 200, resp.text
    h = resp.json()
    assert h["dimension"] == "all" and h["window"] == "d7"
    assert h["total_posts"] == 8

    # Dimension 1: By content (winner highlight + trust priority + window switchable)
    by_content = {item["content_id"]: item for item in h["by_content"]}
    c1_row = by_content[c1]
    c1_cells = {p["platform_code"]: p for p in c1_row["platforms"]}
    assert c1_cells["x"]["metrics"]["source"] == "api"
    assert c1_cells["x"]["metrics"]["er"] == pytest.approx(0.04)
    assert c1_row["winner_platform"] == "bilibili" and c1_row["winner_target_id"] == t1_b
    # Single-platform content has no winner
    assert by_content[c4]["winner_target_id"] is None and by_content[c4]["winner_platform"] is None
    # Switching to latest picks custom snapshot (0.05 on X for c1)
    h_latest = client.get(
        "/api/v1/analytics/history", params={"dimension": "content", "window": "latest"}
    ).json()
    assert h_latest["by_platform"] is None and h_latest["by_topic"] is None
    c1_latest = {item["content_id"]: item for item in h_latest["by_content"]}[c1]
    assert {p["platform_code"]: p for p in c1_latest["platforms"]}["x"]["metrics"]["er"] == pytest.approx(
        0.05
    )

    # Dimension 2: By platform (median vs mean, R-7 boxplot quartiles, missing views excluded, null totals)
    by_platform = {item["platform_code"]: item for item in h["by_platform"]}
    x_plat = by_platform["x"]
    # X ERs sorted: [0.04, 0.06, 0.08, 0.40]
    # R-7 quartiles (n=4): min=0.04, q1=0.055, median=0.07, q3=0.16, max=0.40
    assert x_plat["posts"] == 4 and x_plat["posts_with_er"] == 4
    assert x_plat["median_er"] == pytest.approx(0.07)
    assert x_plat["mean_er"] == pytest.approx(0.145)
    assert x_plat["mean_er"] > x_plat["median_er"]  # viral outlier pulls mean up
    bp = x_plat["boxplot"]
    assert bp["count"] == 4
    assert bp["min"] == pytest.approx(0.04)
    assert bp["q1"] == pytest.approx(0.055)
    assert bp["median"] == pytest.approx(0.07)
    assert bp["q3"] == pytest.approx(0.16)
    assert bp["max"] == pytest.approx(0.40)

    bili_plat = by_platform["bilibili"]
    # 3 bilibili posts, 1 missing views -> posts_with_er == 2, boxplot excludes null views!
    assert bili_plat["posts"] == 3 and bili_plat["posts_with_er"] == 2
    assert bili_plat["boxplot"]["count"] == 2
    assert bili_plat["boxplot"]["median"] == pytest.approx(0.10)
    assert bili_plat["incomplete"] is True

    zhihu_plat = by_platform["zhihu"]
    # Zero snapshots -> every total and ER MUST stay None (NEVER 0!)
    assert zhihu_plat["posts"] == 1 and zhihu_plat["posts_with_metrics"] == 0
    assert zhihu_plat["total_views"] is None and zhihu_plat["total_engagement"] is None
    assert zhihu_plat["median_er"] is None and zhihu_plat["boxplot"] is None

    # Dimension 3: By topic, tag, and series (>= 3 contents)
    topics_map = {t["topic"]: t for t in h["by_topic"]["topics"]}
    assert topics_map["rust"]["content_count"] == 3 and topics_map["rust"]["post_count"] == 6
    assert topics_map["rust"]["best_platform"] == "bilibili"  # bili median 0.10 vs x median 0.06
    tags_map = {t["tag"]: t for t in h["by_topic"]["tags"]}
    assert tags_map["rust"]["count"] == 6 and set(tags_map["rust"]["platforms"]) == {"x", "bilibili"}
    assert tags_map["dev"]["count"] == 2

    # Series: "rust" has 3 contents (>=3), "solo" has 2 contents (<3, excluded!)
    series = h["by_topic"]["series"]
    assert [s["topic"] for s in series] == ["rust"]
    assert len(series[0]["points"]) == 3
    assert [pt["content_title"] for pt in series[0]["points"]] == [
        "Rust Part 1",
        "Rust Part 2",
        "Rust Part 3",
    ]
    assert series[0]["trend_direction"] == "up"

    # Overview also surfaces >= 3 series
    overview = client.get("/api/v1/analytics/overview").json()
    assert [s["topic"] for s in overview["cards"]["series"]] == ["rust"]

    # Dimension 4: By format (dynamic, article, x_thread) + platform x format heatmap
    h_fmt = client.get("/api/v1/analytics/history", params={"dimension": "type"}).json()
    assert h_fmt["by_format"] is not None and h_fmt["by_platform"] is None
    fmts = {f["format_code"]: f for f in h_fmt["by_format"]["formats"]}
    assert fmts["x_thread"]["posts"] == 2  # c1_x and c3_x
    assert fmts["dynamic"]["posts"] == 5  # c2_x, c4_x + 3 bilibili dynamics
    assert fmts["article"]["posts"] == 1  # c5_z
    heat = {(c["platform_code"], c["format_code"]): c for c in h_fmt["by_format"]["heatmap"]}
    assert heat[("x", "x_thread")]["posts"] == 2
    assert heat[("x", "dynamic")]["posts"] == 2
    assert heat[("bilibili", "dynamic")]["posts"] == 3
    assert heat[("zhihu", "article")]["posts"] == 1 and heat[("zhihu", "article")]["median_er"] is None

    # Also validate invalid date range on history analytics
    bad_range = client.get(
        "/api/v1/analytics/history",
        params={"since": "2026-12-10", "until": "2026-12-01"},
    )
    assert bad_range.status_code == 422 and bad_range.json()["error"]["code"] == "INVALID_RANGE"

    # Top posts endpoint
    top = client.get("/api/v1/analytics/top", params={"metric": "er", "window_kind": "d7", "limit": 3}).json()
    assert [item["target_id"] for item in top["items"]] == [t3_x, t2_b, t1_b] or (
        top["items"][0]["target_id"] == t3_x and top["items"][1]["target_id"] == t2_b
    )
    bottom = client.get(
        "/api/v1/analytics/top", params={"metric": "er", "window_kind": "d7", "order": "bottom", "limit": 2}
    ).json()
    assert bottom["items"][0]["target_id"] == t1_x


def test_time_dimension_heatmap_sample_guard_trends_and_anomalies(client: TestClient, db: Database) -> None:
    account(client, "x", "ana-x")
    tz = ZoneInfo("Asia/Shanghai")
    now = utcnow()
    today_local = now.astimezone(tz).date()
    cur_monday = today_local - timedelta(days=today_local.weekday())

    # Publish 19 posts over the last 3 weeks with normal ER = 0.05 (50 / 1000) except:
    # - 1 high anomaly (ER = 0.25 -> 5.0x > 3x)
    # - 1 low anomaly  (ER = 0.01 -> 0.2x < 0.3x)
    # Also place 4 high-ER posts on Tuesday 20:00 Asia/Shanghai to verify slot ranking once >= 20!
    high_tid: str | None = None
    low_tid: str | None = None
    for idx in range(19):
        cid = _make_content(client, title=f"Time Post {idx}", variants={"x": {"body": f"Body {idx}"}})
        week_back = (idx % 3) + 1  # 1..3 weeks ago
        day_offset = 1 if idx < 3 else (idx % 5)  # Tuesday (weekday=1) for first 3
        hour_local = 20 if idx < 3 else 10
        local_dt = datetime.combine(
            cur_monday - timedelta(weeks=week_back) + timedelta(days=day_offset),
            datetime.min.time(),
            tzinfo=tz,
        ).replace(hour=hour_local, minute=idx)
        when_utc = local_dt.astimezone(UTC)
        tid = published(client, db, cid, "x", f"time-{idx}", when_utc)
        if idx == 0:
            likes = 250  # 0.25 -> 5x anomaly high
            high_tid = tid
        elif idx == 1:
            likes = 10  # 0.01 -> 0.2x anomaly low
            low_tid = tid
        elif idx == 2:
            likes = 100  # 0.10 -> pushes Tuesday 20:00 slot median high
        else:
            likes = 50  # 0.05 baseline
        record(client, tid, views=1000, likes=likes, captured_at=when_utc + timedelta(hours=25))

    # With 19 samples (< 20): raw cells shown, sufficient_sample=False, best_slots MUST be []!
    h19 = client.get("/api/v1/analytics/history", params={"dimension": "time", "window": "latest"}).json()
    time19 = h19["by_time"]
    assert time19["granularity"] == "week"
    assert len(time19["trend"]) == 3
    # Week-over-week deltas present on buckets following an adjacent week
    assert time19["trend"][0]["posts_delta"] is None
    assert time19["trend"][1]["posts_delta"] is not None
    assert time19["heatmap"]["sample_size"] == 19
    assert time19["heatmap"]["min_sample_size"] == 20
    assert time19["heatmap"]["sufficient_sample"] is False
    assert time19["heatmap"]["best_slots"] == []
    assert len(time19["heatmap"]["cells"]) > 0

    # Verify 3x / 0.3x anomalies (median is 0.05)
    anomalies = {a["target_id"]: a for a in time19["anomalies"]}
    assert set(anomalies) == {high_tid, low_tid}
    assert anomalies[high_tid]["kind"] == "high" and anomalies[high_tid]["ratio"] == pytest.approx(5.0)
    assert anomalies[low_tid]["kind"] == "low" and anomalies[low_tid]["ratio"] == pytest.approx(0.2)

    # Future `until` (e.g. end of current month/year) must clamp baseline ref_end to `now`,
    # never shifting the 90-day baseline into the future and suppressing anomalies.
    h_future_until = client.get(
        "/api/v1/analytics/history",
        params={
            "dimension": "time",
            "window": "latest",
            "until": (today_local + timedelta(days=120)).isoformat(),
        },
    ).json()
    assert {a["target_id"] for a in h_future_until["by_time"]["anomalies"]} == {high_tid, low_tid}

    # Monthly granularity works cleanly
    h_month = client.get(
        "/api/v1/analytics/history", params={"dimension": "time", "window": "latest", "granularity": "month"}
    ).json()
    assert h_month["by_time"]["granularity"] == "month" and len(h_month["by_time"]["trend"]) >= 1

    # Add 20th valid-ER post at Tuesday 20:00 Asia/Shanghai (note: 12:00 UTC == 20:00 Asia/Shanghai!)
    c20 = _make_content(client, title="Time Post 19", variants={"x": {"body": "Body 19"}})
    t20_local = datetime.combine(
        cur_monday - timedelta(weeks=1) + timedelta(days=1), datetime.min.time(), tzinfo=tz
    ).replace(hour=20, minute=30)
    t20 = published(client, db, c20, "x", "time-19", t20_local.astimezone(UTC))
    record(client, t20, views=1000, likes=120, captured_at=t20_local.astimezone(UTC) + timedelta(hours=25))

    # Now sample_size == 20 -> sufficient_sample=True and best_slots identifies Tuesday 20:00!
    h20 = client.get("/api/v1/analytics/history", params={"dimension": "time", "window": "latest"}).json()
    hm20 = h20["by_time"]["heatmap"]
    assert hm20["sample_size"] == 20 and hm20["sufficient_sample"] is True
    assert len(hm20["best_slots"]) >= 1
    assert (hm20["best_slots"][0]["weekday"], hm20["best_slots"][0]["hour"]) == (1, 20)


# --- 2. Private ETag Cache Headers & 304 Not Modified --------------------------------------------


def test_analytics_private_etag_cache_headers_and_304(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    acc_id = account(client, "x", "ana-x")
    cid = _make_content(client, title="Cached Post", variants={"x": {"body": "Cache me"}})
    when = utcnow() - timedelta(days=8)
    tid = published(client, db, cid, "x", "cache-1", when)
    record(client, tid, views=1000, likes=50, captured_at=when + timedelta(days=7, hours=2))

    endpoints = [
        "/api/v1/analytics/overview",
        f"/api/v1/analytics/contents/{cid}/performance",
        "/api/v1/analytics/accounts",
        f"/api/v1/accounts/{acc_id}/analytics",
        "/api/v1/analytics/history",
        "/api/v1/analytics/top",
        "/api/v1/analytics/export.csv",
    ]
    etags: dict[str, str] = {}
    for url in endpoints:
        r1 = client.get(url)
        assert r1.status_code == 200, f"{url}: {r1.text}"
        cc = r1.headers["cache-control"]
        assert "private" in cc and "public" not in cc and "max-age=60" in cc and "must-revalidate" in cc
        vary = r1.headers.get("vary", "")
        assert "Cookie" in vary and "Authorization" in vary
        etag = r1.headers["etag"]
        assert etag.startswith('W/"') and etag.endswith('"')
        etags[url] = etag

        # Matching If-None-Match -> 304 Not Modified with empty body & private headers!
        r2 = client.get(url, headers={"If-None-Match": etag})
        assert r2.status_code == 304, f"{url} expected 304, got {r2.status_code}"
        assert r2.content == b""
        assert r2.headers["etag"] == etag
        assert "private" in r2.headers["cache-control"]

        # RFC 9110 weak comparison accepts unprefixed quoted tag in a list
        strong_form = etag.removeprefix("W/")
        r3 = client.get(url, headers={"If-None-Match": f'"unrelated", {strong_form}'})
        assert r3.status_code == 304

    # Recording a new metric invalidates ETag -> 200 with a new ETag!
    record(client, tid, views=2000, likes=300)
    refreshed = client.get(
        "/api/v1/analytics/history",
        params={"window": "latest"},
        headers={"If-None-Match": etags["/api/v1/analytics/history"]},
    )
    assert refreshed.status_code == 200
    assert refreshed.headers["etag"] != etags["/api/v1/analytics/history"]

    # Cross-user ETag isolation: bob has distinct owner-scoped ETag and never gets 304 with ana's ETag
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        bob_r1 = bob.get(
            "/api/v1/analytics/overview", headers={"If-None-Match": etags["/api/v1/analytics/overview"]}
        )
        assert bob_r1.status_code == 200
        assert bob_r1.headers["etag"] != etags["/api/v1/analytics/overview"]
        assert "private" in bob_r1.headers["cache-control"]


# --- 3. Rule-Based Topic Suggestions -------------------------------------------------------------


def test_rule_based_topic_suggestions(client: TestClient, db: Database) -> None:
    h = csrf(client)
    # Active Zhihu account with positioning mentioning "PostgreSQL"
    z_acc = client.post(
        "/api/v1/accounts",
        json={
            "platform_code": "zhihu",
            "display_name": "数据库专栏",
            "positioning": "深入拆解 PostgreSQL 与索引调优",
            "notes": "重点写架构实战",
        },
        headers=h,
    ).json()
    # Disabled X account (should not match!)
    x_acc = account(client, "x", "x-old")

    now = utcnow()
    # Topic A ("PostgreSQL"): high ER (0.30), >60d ago, matches Zhihu profile & platform -> SUGGEST!
    c_pg = _make_content(
        client,
        title="PG 18 实战",
        content_type="article",
        topics=["PostgreSQL"],
        variants={"zhihu": {"title": "PG 18 实战", "body": "PostgreSQL body"}},
    )
    t_pg = published(client, db, c_pg, "zhihu", "sug-pg", now - timedelta(days=75))
    record(client, t_pg, views=1000, likes=300, captured_at=now - timedelta(days=67, hours=12))

    # Topic B ("RecentHit"): high ER (0.28), published 20 days ago (<=60d) -> NOT suggested!
    c_recent = _make_content(
        client,
        title="Recent Hit",
        content_type="article",
        topics=["RecentHit"],
        variants={"zhihu": {"title": "Recent Hit", "body": "Recent body"}},
    )
    t_rec = published(client, db, c_recent, "zhihu", "sug-rec", now - timedelta(days=20))
    record(client, t_rec, views=1000, likes=280, captured_at=now - timedelta(days=12, hours=12))

    # Topic C ("LowTopic"): low ER (0.02..0.05) keeps overall median at 0.135 so high-ER topics stand out
    for i, likes in enumerate((20, 30, 40, 50)):
        c_low = _make_content(
            client,
            title=f"Low Topic {i}",
            content_type="article",
            topics=["LowTopic"],
            variants={"zhihu": {"title": f"Low Topic {i}", "body": "Low body"}},
        )
        t_low = published(client, db, c_low, "zhihu", f"sug-low-{i}", now - timedelta(days=80 + i))
        record(client, t_low, views=1000, likes=likes, captured_at=now - timedelta(days=72 + i, hours=12))

    # Topic D ("ScheduledTopic"): high ER (0.22), 80 days ago, but ALREADY has a scheduled idea -> DEDUP skip!
    c_sched = _make_content(
        client,
        title="Scheduled Topic",
        content_type="article",
        topics=["ScheduledTopic"],
        variants={"zhihu": {"title": "Scheduled Topic", "body": "Body"}},
    )
    t_sched = published(client, db, c_sched, "zhihu", "sug-sched", now - timedelta(days=80))
    record(client, t_sched, views=1000, likes=220, captured_at=now - timedelta(days=72, hours=12))
    client.post(
        "/api/v1/ideas",
        json={"title": "已有排期", "topics": ["ScheduledTopic"], "status": "scheduled"},
        headers=h,
    )

    # Topic E ("OrphanX"): high ER (0.24), 80 days ago on X, then X account gets disabled -> no active match!
    c_x = _make_content(
        client,
        title="Orphan X",
        content_type="dynamic",
        topics=["OrphanX"],
        variants={"x": {"body": "Orphan X post"}},
    )
    t_x = published(client, db, c_x, "x", "sug-x", now - timedelta(days=80))
    record(client, t_x, views=1000, likes=240, captured_at=now - timedelta(days=72, hours=12))
    with db.session() as session:
        acc_row = session.get_one(Account, uuid.UUID(x_acc))
        acc_row.status = "disabled"
        session.commit()

    # Dry run previews without writing ideas or audit logs
    dry = client.post("/api/v1/ideas/suggest", json={"dry_run": True}, headers=h)
    assert dry.status_code == 200, dry.text
    dry_data = dry.json()
    assert [c["topic"] for c in dry_data["created"]] == ["PostgreSQL"]
    assert dry_data["created"][0]["idea"] is None
    assert "idea.suggested" not in actions(db)

    # Real run writes inbox idea, never auto-schedules, logs audit event
    res = client.post("/api/v1/ideas/suggest", json={}, headers=h)
    assert res.status_code == 200, res.text
    out = res.json()
    assert [c["topic"] for c in out["created"]] == ["PostgreSQL"]
    item = out["created"][0]
    assert item["idea"]["status"] == "inbox"
    assert item["idea"]["scheduled_for"] is None
    assert "PostgreSQL" in item["idea"]["note"] and item["er_lift"] > 1.0
    assert any(
        m["account_id"] == z_acc["id"] and "profile" in m["match_reasons"] for m in item["matched_accounts"]
    )
    skipped_map = {s["topic"]: s["reason"] for s in out["skipped"]}
    assert skipped_map["ScheduledTopic"] == "duplicate_open_idea"
    assert skipped_map["OrphanX"] == "no_matching_account"
    assert "idea.suggested" in actions(db)

    # Calling again deduplicates against the newly created inbox idea!
    res2 = client.post("/api/v1/ideas/suggest", json={}, headers=h)
    assert res2.status_code == 200
    assert res2.json()["created"] == []
    assert {s["topic"]: s["reason"] for s in res2.json()["skipped"]}["PostgreSQL"] == "duplicate_open_idea"


# --- 4. Weekly Reports, Markdown Export, Webhook & Monday Idle-Safe Tick -------------------------


def test_weekly_report_generation_upsert_markdown_webhook_and_privacy(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    h = csrf(client)
    x_acc = account(client, "x", "ana-x")
    b_acc = account(client, "bilibili", "ana-b")

    tz = ZoneInfo("Asia/Shanghai")
    now = utcnow()
    last_mon = report_service.last_completed_week_start(now, "Asia/Shanghai")
    last_sun = last_mon + timedelta(days=6)
    next_mon = last_mon + timedelta(days=7)

    # Account snapshots covering period_start -> period_end for follower net gain (+120 on X, +250 on B站)
    with db.session() as session:
        ana = session.scalars(select(User).where(User.username == "ana")).one()
        ana_actor = Actor.human(ana.id, ana.role)
        account_analytics.record_manual_snapshot(
            session, ana_actor, uuid.UUID(x_acc), {"followers": 1000}, captured_on=last_mon
        )
        account_analytics.record_manual_snapshot(
            session, ana_actor, uuid.UUID(x_acc), {"followers": 1120}, captured_on=last_sun
        )
        account_analytics.record_manual_snapshot(
            session, ana_actor, uuid.UUID(b_acc), {"followers": 2000}, captured_on=last_mon
        )
        account_analytics.record_manual_snapshot(
            session, ana_actor, uuid.UUID(b_acc), {"followers": 2250}, captured_on=last_sun
        )
        # Seed a subscribed webhook for report.generated
        session.add(
            Webhook(
                name="Weekly Digest Hook",
                url="https://hooks.example.com/weekly",
                secret_enc="placeholder-ciphertext",
                events=["report.generated"],
                enabled=True,
                created_by=ana.id,
            )
        )
        session.commit()

    # Create 3 prior baseline posts on X (ER = 0.05) + 1 anomalous high post in report week (ER = 0.25 = 5x)
    # plus 1 lower post on Bilibili in report week (ER = 0.04) -> best/worst highlights + ER anomaly!
    for i in range(3):
        cid = _make_content(
            client, title=f"Prior X {i}", topics=["ai"], variants={"x": {"body": f"prior {i}"}}
        )
        when = (
            datetime.combine(last_mon - timedelta(days=14 + i), datetime.min.time(), tzinfo=tz)
            .replace(hour=10)
            .astimezone(UTC)
        )
        tid = published(client, db, cid, "x", f"rep-base-{i}", when)
        record(client, tid, views=1000, likes=50, captured_at=when + timedelta(hours=25))

    c_best = _make_content(
        client, title="Weekly Winner | Special", topics=["ai"], variants={"x": {"body": "winner"}}
    )
    t_best_time = (
        datetime.combine(last_mon + timedelta(days=2), datetime.min.time(), tzinfo=tz)
        .replace(hour=20)
        .astimezone(UTC)
    )
    t_best = published(client, db, c_best, "x", "rep-best", t_best_time)
    record(client, t_best, views=1000, likes=250, captured_at=t_best_time + timedelta(hours=25))

    c_worst = _make_content(
        client, title="Weekly Lower", topics=["ops"], variants={"bilibili": {"body": "lower"}}
    )
    t_worst_time = (
        datetime.combine(last_mon + timedelta(days=3), datetime.min.time(), tzinfo=tz)
        .replace(hour=11)
        .astimezone(UTC)
    )
    t_worst = published(client, db, c_worst, "bilibili", "rep-worst", t_worst_time)
    record(client, t_worst, views=1000, likes=40, captured_at=t_worst_time + timedelta(hours=25))

    # Next week plan: mixed unscored + scored scheduled ideas on the same date (and undated)
    # to verify identical NULLS-LAST ordering across SQLite and PostgreSQL, plus 1 scheduled target.
    same_day = (next_mon + timedelta(days=1)).isoformat()
    client.post(
        "/api/v1/ideas",
        json={
            "title": "下周未评分选题",
            "status": "scheduled",
            "topics": ["ai|ops"],
            "score": None,
            "scheduled_for": same_day,
        },
        headers=h,
    )
    client.post(
        "/api/v1/ideas",
        json={
            "title": "下周重点选题",
            "status": "scheduled",
            "topics": ["ai"],
            "score": 88,
            "scheduled_for": same_day,
        },
        headers=h,
    )
    client.post(
        "/api/v1/ideas",
        json={"title": "待定日期未评分", "status": "scheduled", "score": None},
        headers=h,
    )
    client.post(
        "/api/v1/ideas",
        json={"title": "待定日期高分", "status": "scheduled", "score": 75},
        headers=h,
    )
    c_next = _make_content(client, title="Next Week Scheduled Post", variants={"x": {"body": "scheduled"}})
    future_slot = max(
        now + timedelta(hours=2),
        datetime.combine(next_mon + timedelta(days=2), datetime.min.time(), tzinfo=tz)
        .replace(hour=15)
        .astimezone(UTC),
    )
    # Keep future_slot within next_mon..next_mon+6d when next_mon is current week
    if future_slot < datetime.combine(
        next_mon + timedelta(days=7), datetime.min.time(), tzinfo=tz
    ).astimezone(UTC):
        publish(
            client,
            {"content_id": c_next, "targets": [{"platform": "x"}], "scheduled_at": future_slot.isoformat()},
            key="rep-next-sched",
        )

    # Validation checks: non-Monday & future week rejected
    bad_day = client.post(
        "/api/v1/reports/generate",
        json={"period_start": (last_mon + timedelta(days=1)).isoformat()},
        headers=h,
    )
    assert bad_day.status_code == 422 and bad_day.json()["error"]["code"] == "INVALID_PERIOD_START"
    future_mon = client.post(
        "/api/v1/reports/generate",
        json={"period_start": (next_mon + timedelta(days=7)).isoformat()},
        headers=h,
    )
    assert future_mon.status_code == 422 and future_mon.json()["error"]["code"] == "PERIOD_IN_FUTURE"

    # Generate default (last completed week) report!
    gen = client.post("/api/v1/reports/generate", json={}, headers=h)
    assert gen.status_code == 201, gen.text
    rep = gen.json()
    assert rep["period_start"] == last_mon.isoformat()
    assert rep["period_end"] == last_sun.isoformat()

    # Check all 5 blocks in structured data
    data = rep["data"]
    assert data["summary"]["published_count"] == 2
    assert len(data["published"]) == 2
    plats = {p["platform_code"]: p for p in data["platforms"]}
    assert plats["x"]["follower_net_gain"] == 120 and plats["x"]["posts"] == 1
    assert plats["bilibili"]["follower_net_gain"] == 250 and plats["bilibili"]["posts"] == 1
    assert data["highlights"]["best"]["target_id"] == t_best
    assert len(data["highlights"]["best"]["reasons"]) >= 1
    assert data["highlights"]["worst"]["target_id"] == t_worst
    assert any(a["target_id"] == t_best and a["kind"] == "high" for a in data["observations"]["er_anomalies"])
    assert [i["title"] for i in data["next_week_plan"]["scheduled_ideas"]] == [
        "下周重点选题",
        "下周未评分选题",
        "待定日期高分",
        "待定日期未评分",
    ]
    assert len(data["next_week_plan"]["scheduled_targets"]) == 1

    # Check Markdown download endpoint & all 5 headings + pipe escaping
    md_res = client.get(f"/api/v1/reports/{rep['id']}/markdown")
    assert md_res.status_code == 200
    assert md_res.headers["content-type"].startswith("text/markdown")
    assert f'filename="banyan-report-{last_mon.isoformat()}.md"' in md_res.headers["content-disposition"]
    md = md_res.text
    for heading in (
        "## 1. 本周发布",
        "## 2. 各平台数据",
        "## 3. 表现最好 / 最差",
        "## 4. 观察",
        "## 5. 下周计划",
    ):
        assert heading in md
    assert "Weekly Winner \\| Special" in md
    assert "ai\\|ops" in md
    assert report_service._safe_md_link("https://example.com/a|b\nc") == "[查看](https://example.com/a%7Cbc)"
    assert "+120" in md and "+250" in md

    # Check webhook.deliver job for report.generated AND audit log!
    with db.read_session() as session:
        wh_jobs = list(session.scalars(select(Job).where(Job.type == "webhook.deliver")).all())
        report_hooks = [j for j in wh_jobs if j.payload.get("event") == "report.generated"]
        assert len(report_hooks) == 1
        assert report_hooks[0].payload["payload"]["data"]["report_id"] == rep["id"]
    assert "report.generated" in actions(db)

    # Re-generating same period upserts cleanly (still 1 row in reports table!)
    gen2 = client.post("/api/v1/reports/generate", json={"period_start": last_mon.isoformat()}, headers=h)
    assert gen2.status_code == 201
    assert gen2.json()["id"] == rep["id"]
    listed = client.get("/api/v1/reports").json()
    assert listed["total"] == 1 and listed["items"][0]["summary"]["published_count"] == 2
    assert client.get(f"/api/v1/reports/{rep['id']}").status_code == 200

    # Privacy: another user cannot see ana's report
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get("/api/v1/reports").json()["total"] == 0
        assert bob.get(f"/api/v1/reports/{rep['id']}").status_code == 404
        assert bob.get(f"/api/v1/reports/{rep['id']}/markdown").status_code == 404


def test_monday_report_auto_schedule_and_zero_idle_write_locks(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Seed 2 users: active user with an account, and an active user with NO accounts/contents
    active_user = add_user(db, "alice")
    add_user(db, "empty_user")
    with db.session() as session:
        session.add(
            Account(
                owner_id=active_user.id,
                platform_code="x",
                display_name="Alice X",
                handle="@alice",
                status="active",
            )
        )
        session.commit()

    # Spy on db.session() write transactions
    write_calls = 0
    real_session = db.session

    def counted_session() -> Any:
        nonlocal write_calls
        write_calls += 1
        return real_session()

    monkeypatch.setattr(db, "session", counted_session)

    # 1. Non-Monday (Wednesday 2026-12-09 09:00 Asia/Shanghai): ZERO write locks, ZERO jobs!
    wed_utc = datetime(2026, 12, 9, 1, 0, tzinfo=UTC)
    monkeypatch.setattr(report_service, "utcnow", lambda: wed_utc)
    report_flows.schedule_weekly_reports(db)
    assert write_calls == 0

    # 2. Monday (2026-12-07 09:00 Asia/Shanghai = 01:00 UTC): enqueues report.generate for alice only!
    mon_utc = datetime(2026, 12, 7, 1, 0, tzinfo=UTC)
    monkeypatch.setattr(report_service, "utcnow", lambda: mon_utc)
    report_flows.schedule_weekly_reports(db)
    assert write_calls == 1

    with db.read_session() as session:
        queued = list(session.scalars(select(Job).where(Job.type == "report.generate")).all())
        assert len(queued) == 1
        assert queued[0].payload == {"owner_id": str(active_user.id), "period_start": "2026-11-30"}
        assert queued[0].idempotency_key == f"report.generate:{active_user.id}:2026-11-30"

    # 3. Second tick while job already queued -> ZERO write locks!
    write_calls = 0
    report_flows.schedule_weekly_reports(db)
    assert write_calls == 0

    # 4. Run the worker to generate the report (restore db.session for worker execution)
    monkeypatch.setattr(db, "session", real_session)
    run_jobs(db)

    with db.read_session() as session:
        rep = session.scalar(select(Report).where(Report.owner_id == active_user.id))
        assert rep is not None
        assert rep.period_start == date(2026, 11, 30) and rep.period_end == date(2026, 12, 6)
        audit_row = session.scalar(
            select(AuditLog).where(AuditLog.action == "report.generated", AuditLog.target_id == str(rep.id))
        )
        assert (
            audit_row is not None
            and audit_row.actor_type == "system"
            and audit_row.meta["trigger"] == "scheduled"
        )

    # 5. Subsequent Monday tick after report exists -> read-only check finds it and takes ZERO write locks!
    write_calls = 0
    monkeypatch.setattr(db, "session", counted_session)
    report_flows.schedule_weekly_reports(db)
    assert write_calls == 0


# --- 5. SQLite vs PostgreSQL 18 seed-demo & Analytics Parity (docs/12 §1) ------------------------


def _normalize_parity(value: Any) -> Any:
    """Strip per-run UUIDs and volatile timestamps so SQLite and PostgreSQL payloads compare cleanly."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if k in ("generated_at", "created_at", "updated_at"):
                continue
            if k in (
                "id",
                "target_id",
                "job_id",
                "content_id",
                "account_id",
                "winner_target_id",
                "report_id",
            ):
                out[k] = "<id>" if v is not None else None
            elif k == "best" and isinstance(v, dict):
                out[k] = {bk: ("<id>" if bv is not None else None) for bk, bv in v.items()}
            elif k in ("top", "bottom") and isinstance(v, list):
                out[k] = [_normalize_parity(item) for item in v]
            else:
                out[k] = _normalize_parity(v)
        return out
    if isinstance(value, list):
        return [_normalize_parity(item) for item in value]
    if isinstance(value, str):
        return _UUID_RE.sub("<id>", value)
    if isinstance(value, float):
        return round(value, 6)
    return value


def test_sqlite_vs_postgres_seed_demo_and_analytics_parity(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """docs/12 §1 P3 acceptance criterion: SQLite and PostgreSQL produce identical seed-demo & analytics."""
    if db.dialect != "postgresql":
        pytest.skip("SQLite vs PostgreSQL 18 parity test runs on the postgresql fixture")

    # Freeze clock across both databases so relative timestamps are 100% identical.
    frozen_now = datetime(2026, 12, 7, 2, 0, 0, tzinfo=UTC)  # Monday 10:00 Asia/Shanghai
    import banyan.clock as clock_mod
    import banyan.demo as demo_mod
    import banyan.services.account_analytics as acc_analytics_mod
    import banyan.services.analytics as analytics_mod
    import banyan.services.history_analytics as hist_mod
    import banyan.services.metrics as metrics_mod
    import banyan.services.reports as reports_mod
    import banyan.services.topic_suggestions as suggest_mod

    for mod in (
        clock_mod,
        demo_mod,
        analytics_mod,
        acc_analytics_mod,
        hist_mod,
        metrics_mod,
        reports_mod,
        suggest_mod,
    ):
        monkeypatch.setattr(mod, "utcnow", lambda: frozen_now)

    sqlite_dir = tmp_path / "sqlite_data"
    pg_dir = tmp_path / "pg_data"
    sqlite_url = f"sqlite:///{(tmp_path / 'parity.db').resolve()}"
    migrate.upgrade(sqlite_url)
    sqlite_db = Database(sqlite_url)

    def _collect_outputs(target_db: Database, data_dir: Path) -> dict[str, Any]:
        settings = Settings(data_dir=data_dir, run_worker=False)
        seeded = demo.seed(target_db, settings, "parity-pass-123")
        with _client(target_db, data_dir) as c:
            assert (
                c.post(
                    "/api/v1/auth/login", json={"login": "demo", "password": "parity-pass-123"}
                ).status_code
                == 200
            )
            h = csrf(c)
            overview = c.get("/api/v1/analytics/overview").json()
            accounts_view = c.get("/api/v1/analytics/accounts").json()
            hist_d7 = c.get(
                "/api/v1/analytics/history", params={"window": "d7", "granularity": "week"}
            ).json()
            hist_latest = c.get(
                "/api/v1/analytics/history", params={"window": "latest", "granularity": "month"}
            ).json()
            top = c.get(
                "/api/v1/analytics/top", params={"metric": "er", "window_kind": "d7", "limit": 5}
            ).json()
            suggested = c.post("/api/v1/ideas/suggest", json={}, headers=h).json()
            report = c.post("/api/v1/reports/generate", json={}, headers=h).json()
            report_md = c.get(f"/api/v1/reports/{report['id']}/markdown").text
            assert len(suggested["created"]) >= 1
            assert any(item["topic"] == "工作流拆解" for item in suggested["created"])
            assert report["data"]["summary"]["published_count"] == 5
            assert len(hist_d7["by_topic"]["series"]) >= 1
            return {
                "counts": seeded.counts,
                "overview": _normalize_parity(overview),
                "accounts": _normalize_parity(accounts_view),
                "hist_d7": _normalize_parity(hist_d7),
                "hist_latest": _normalize_parity(hist_latest),
                "top": _normalize_parity(top),
                "suggested": _normalize_parity(suggested),
                "report_data": _normalize_parity(report["data"]),
                "report_md": report_md,
            }

    try:
        sqlite_out = _collect_outputs(sqlite_db, sqlite_dir)
        pg_out = _collect_outputs(db, pg_dir)
        assert sqlite_out["counts"] == pg_out["counts"]
        assert sqlite_out["overview"] == pg_out["overview"]
        assert sqlite_out["accounts"] == pg_out["accounts"]
        assert sqlite_out["hist_d7"] == pg_out["hist_d7"]
        assert sqlite_out["hist_latest"] == pg_out["hist_latest"]
        assert sqlite_out["top"] == pg_out["top"]
        assert sqlite_out["suggested"] == pg_out["suggested"]
        assert sqlite_out["report_data"] == pg_out["report_data"]
        assert sqlite_out["report_md"] == pg_out["report_md"]
    finally:
        sqlite_db.dispose()
