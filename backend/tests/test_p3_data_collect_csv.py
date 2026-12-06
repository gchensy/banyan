"""P3 Wave 3B dual-DB tests: account snapshots, account analytics & anomalies, automated daily
collection (metrics.collect_account & metrics.collect_post) with 1h/backoff/zero-DB-session-I/O
guarantees, idle tick zero-write-locks, and 3-step CSV import & rollback (SQLite + PostgreSQL 18)."""

from __future__ import annotations

import asyncio
import contextlib
import http.server
import json
import threading
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update
from test_analytics import published, record
from test_identity import _client, actions, add_user, csrf, login
from test_publishing import account, approved_content, make_due, publish, run_jobs, target_of

from banyan import jobs
from banyan.channels import McpParseError
from banyan.clock import utcnow
from banyan.db.base import Database
from banyan.flows import collection as collection_flows
from banyan.flows import webhooks as webhook_flows
from banyan.models import (
    AccountSnapshot,
    AuditLog,
    Job,
    PublishTarget,
)
from banyan.services import collection as collection_service
from banyan.webhooks_net import DeliveryResult
from banyan.worker import Worker

# -------------------------------------------------------------------------------------------------
# Helpers & Local Mock Servers (X API v2 + Streamable HTTP MCP)
# -------------------------------------------------------------------------------------------------


class _SessionTracker:
    """Tracks concurrently open DB sessions to prove ZERO DB sessions are held across external I/O."""

    def __init__(self, db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
        self.active = 0
        self.observations: list[tuple[str, int]] = []
        orig_session = db.session
        orig_read = db.read_session

        @contextlib.contextmanager
        def tracked_session() -> Iterator[Any]:
            self.active += 1
            try:
                with orig_session() as s:
                    yield s
            finally:
                self.active -= 1

        @contextlib.contextmanager
        def tracked_read() -> Iterator[Any]:
            self.active += 1
            try:
                with orig_read() as s:
                    yield s
            finally:
                self.active -= 1

        monkeypatch.setattr(db, "session", tracked_session)
        monkeypatch.setattr(db, "read_session", tracked_read)

    def observe(self, label: str) -> None:
        self.observations.append((label, self.active))


class _MockXCollectServer:
    """In-process HTTP server emulating X API v2 submit + account/post metrics collection."""

    def __init__(self, tracker: _SessionTracker | None = None) -> None:
        self.tracker = tracker
        self.me_status = 200
        self.me_metrics: dict[str, Any] = {
            "followers_count": 4200,
            "following_count": 180,
            "tweet_count": 312,
            "like_count": 8900,
        }
        self.post_status = 200
        self.post_metrics: dict[str, dict[str, Any]] = {}
        self.me_calls = 0
        self.post_calls: list[str] = []
        self._next_tweet_id = 9000

        state = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if state.tracker is not None:
                    state.tracker.observe(f"GET {path}")
                if path == "/2/users/me":
                    state.me_calls += 1
                    if state.me_status != 200:
                        self._send_json(state.me_status, {"detail": f"mock x error {state.me_status}"})
                        return
                    self._send_json(
                        200,
                        {
                            "data": {
                                "id": "88001122",
                                "username": "banyan_x",
                                "name": "Banyan X",
                                "public_metrics": dict(state.me_metrics),
                            }
                        },
                    )
                    return
                if path.startswith("/2/tweets/"):
                    tid = path.rsplit("/", 1)[-1]
                    state.post_calls.append(tid)
                    if state.post_status != 200:
                        self._send_json(
                            state.post_status, {"detail": f"mock tweet error {state.post_status}"}
                        )
                        return
                    pm = state.post_metrics.get(
                        tid,
                        {
                            "impression_count": 5000,
                            "like_count": 210,
                            "reply_count": 18,
                            "retweet_count": 12,
                            "quote_count": 3,
                            "bookmark_count": 44,
                        },
                    )
                    self._send_json(200, {"data": {"id": tid, "public_metrics": pm}})
                    return
                self._send_json(404, {"detail": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if state.tracker is not None:
                    state.tracker.observe(f"POST {path}")
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                if path == "/2/tweets":
                    body = json.loads(raw_body.decode("utf-8"))
                    state._next_tweet_id += 1
                    tid = str(state._next_tweet_id)
                    self._send_json(201, {"data": {"id": tid, "text": body["text"]}})
                    return
                self._send_json(404, {"detail": "not found"})

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class _MockMcpCollectServer:
    """In-process Streamable HTTP MCP server for account_profile and post_metrics collection."""

    def __init__(self, tracker: _SessionTracker | None = None, *, platform: str = "bilibili") -> None:
        self.tracker = tracker
        self.platform = platform
        self.profile_payload: dict[str, Any] = {
            "followers": 12800,
            "following": 50,
            "posts_count": 64,
            "likes_total": 99000,
            "reads_total": 450000,
            # collects_total intentionally omitted to prove NULL preservation
        }
        self.post_payload: dict[str, Any] = {
            "views": 10000,
            "likes": 620,
            "comments": 48,
            "shares": 35,
            "saves": 190,
        }
        self.calls: list[tuple[str, dict[str, Any]]] = []
        state = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def _send(self, code: int, payload: dict[str, Any] | None = None) -> None:
                raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "mcp-collect-sess-1")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if raw:
                    self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                if state.tracker is not None:
                    state.tracker.observe("POST /mcp")
                length = int(self.headers.get("Content-Length", "0"))
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
                method = msg.get("method")
                req_id = msg.get("id")
                if req_id is None:
                    self._send(202)
                    return
                if method == "initialize":
                    self._send(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "protocolVersion": "2025-03-26",
                                "capabilities": {"tools": {}},
                                "serverInfo": {"name": "mock-mcp-collect", "version": "1.0.0"},
                            },
                        },
                    )
                    return
                if method == "tools/call":
                    params = msg.get("params") or {}
                    tool = str(params.get("name") or "")
                    args = dict(params.get("arguments") or {})
                    state.calls.append((tool, args))
                    if tool == "get_profile":
                        data = dict(state.profile_payload)
                    elif tool == "get_post_metrics":
                        data = dict(state.post_payload)
                    else:
                        self._send(
                            200,
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": {
                                    "isError": True,
                                    "content": [{"type": "text", "text": f"Unknown tool {tool}"}],
                                },
                            },
                        )
                        return
                    self._send(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"content": [{"type": "text", "text": json.dumps(data)}]},
                        },
                    )
                    return
                self._send(404, {"error": "unknown method"})

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}/mcp"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana", role="admin")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def _local_today(tz_name: str = "Asia/Shanghai") -> date:
    return utcnow().astimezone(ZoneInfo(tz_name)).date()


def _create_x_api_setup(
    client: TestClient,
    mock_x: _MockXCollectServer,
    *,
    is_default_collect: bool = True,
    is_default_publish: bool = True,
    handle: str = "@banyan_x",
) -> tuple[str, str]:
    h = csrf(client)
    acc = client.post(
        "/api/v1/accounts",
        json={"platform_code": "x", "display_name": "Banyan X", "handle": handle},
        headers=h,
    )
    assert acc.status_code == 201, acc.text
    acc_id: str = acc.json()["id"]

    cred = client.post(
        f"/api/v1/accounts/{acc_id}/credentials",
        json={"kind": "oauth", "secret": {"bearer_token": "tok-x-collect-123"}},
        headers=h,
    )
    assert cred.status_code == 200, cred.text

    ch = client.post(
        "/api/v1/channels",
        json={
            "kind": "api",
            "name": "X Official API",
            "config_public": {
                "platform": "x",
                "api_base_url": mock_x.base_url,
                "allow_private_network": True,
            },
        },
        headers=h,
    )
    assert ch.status_code == 201, ch.text
    ch_id: str = ch.json()["channel"]["id"]

    link = client.post(
        f"/api/v1/channels/{ch_id}/accounts",
        json={
            "account_ids": [acc_id],
            "is_default_publish": is_default_publish,
            "is_default_collect": is_default_collect,
        },
        headers=h,
    )
    assert link.status_code == 200, link.text
    return acc_id, ch_id


def _register_metrics_webhook(client: TestClient) -> str:
    h = csrf(client)
    resp = client.post(
        "/api/v1/webhooks",
        json={
            "name": "Metrics Hook",
            "url": "https://93.184.216.34/hooks/metrics",
            "events": ["metrics.collected"],
        },
        headers=h,
    )
    assert resp.status_code == 201, resp.text
    wh_id: str = resp.json()["webhook"]["id"]
    return wh_id


def _stub_webhook_deliver(monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid real outbound HTTPS calls when draining queued jobs in collection tests."""
    monkeypatch.setattr(
        webhook_flows,
        "deliver_http",
        lambda *_args, **_kwargs: DeliveryResult(success=True, status_code=200, duration_ms=1),
    )


def _shift_account_collect_history(db: Database, account_id: str, delta: timedelta) -> None:
    """Simulate ``delta`` elapsing by shifting all collection audit rows for ``account_id`` backwards."""
    with db.session() as session:
        rows = list(
            session.scalars(
                select(AuditLog).where(
                    AuditLog.target_type == "account",
                    AuditLog.target_id == account_id,
                    AuditLog.action.in_(("metrics.account_collected", "metrics.account_collect_failed")),
                )
            )
        )
        for row in rows:
            row.created_at = row.created_at - delta
        session.commit()


# -------------------------------------------------------------------------------------------------
# 1. Account Snapshots CRUD & Privacy
# -------------------------------------------------------------------------------------------------


def test_account_snapshots_upsert_filter_and_manual_only_delete(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    acc_id = account(client, "x", "ana")
    h = csrf(client)
    today = _local_today()
    yesterday = today - timedelta(days=1)

    # Create manual snapshot; missing metrics stay None, NEVER 0
    r1 = client.post(
        f"/api/v1/accounts/{acc_id}/snapshots",
        json={"captured_on": yesterday.isoformat(), "followers": 1000, "likes_total": 5000},
        headers=h,
    )
    assert r1.status_code == 201, r1.text
    s1 = r1.json()
    assert s1["source"] == "manual"
    assert s1["followers"] == 1000 and s1["likes_total"] == 5000
    assert s1["following"] is None and s1["reads_total"] is None and s1["collects_total"] is None

    # Upsert on the same (account_id, captured_on, source="manual") updates instead of duplicating
    r2 = client.post(
        f"/api/v1/accounts/{acc_id}/snapshots",
        json={"captured_on": yesterday.isoformat(), "followers": 1150, "posts_count": 20},
        headers=h,
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["id"] == s1["id"]
    assert r2.json()["followers"] == 1150 and r2.json()["posts_count"] == 20
    assert r2.json()["likes_total"] is None

    # Zero is a valid metric count (distinct from missing/None)
    r0 = client.post(
        f"/api/v1/accounts/{acc_id}/snapshots",
        json={"captured_on": (yesterday - timedelta(days=1)).isoformat(), "followers": 0},
        headers=h,
    )
    assert r0.status_code == 201 and r0.json()["followers"] == 0 and r0.json()["likes_total"] is None
    assert (
        client.delete(f"/api/v1/accounts/{acc_id}/snapshots/{r0.json()['id']}", headers=h).status_code == 204
    )

    # Validation: negative count, empty metrics, future date
    neg = client.post(f"/api/v1/accounts/{acc_id}/snapshots", json={"followers": -5}, headers=h)
    assert neg.status_code == 422
    empty = client.post(f"/api/v1/accounts/{acc_id}/snapshots", json={}, headers=h)
    assert empty.status_code == 422 and empty.json()["error"]["code"] == "NO_METRICS"
    fut = client.post(
        f"/api/v1/accounts/{acc_id}/snapshots",
        json={"captured_on": (today + timedelta(days=2)).isoformat(), "followers": 10},
        headers=h,
    )
    assert fut.status_code == 422 and fut.json()["error"]["code"] == "CAPTURED_IN_FUTURE"

    # Insert an api snapshot on today directly so we can test source filter & delete restriction
    with db.session() as session:
        api_snap = AccountSnapshot(
            account_id=uuid.UUID(acc_id),
            captured_on=today,
            followers=1200,
            source="api",
            raw={"ok": True},
        )
        session.add(api_snap)
        session.commit()
        api_snap_id = str(api_snap.id)

    # List with source and date range filters
    all_snaps = client.get(f"/api/v1/accounts/{acc_id}/snapshots").json()
    assert all_snaps["total"] == 2
    api_only = client.get(f"/api/v1/accounts/{acc_id}/snapshots", params={"source": "api"}).json()
    assert api_only["total"] == 1 and api_only["items"][0]["id"] == api_snap_id
    ranged = client.get(
        f"/api/v1/accounts/{acc_id}/snapshots",
        params={"since": yesterday.isoformat(), "until": yesterday.isoformat()},
    ).json()
    assert ranged["total"] == 1 and ranged["items"][0]["source"] == "manual"
    bad_range = client.get(
        f"/api/v1/accounts/{acc_id}/snapshots",
        params={"since": today.isoformat(), "until": yesterday.isoformat()},
    )
    assert bad_range.status_code == 422 and bad_range.json()["error"]["code"] == "INVALID_RANGE"

    # Cannot delete non-manual snapshot
    del_api = client.delete(f"/api/v1/accounts/{acc_id}/snapshots/{api_snap_id}", headers=h)
    assert del_api.status_code == 409 and del_api.json()["error"]["code"] == "NOT_MANUAL"

    # Can delete manual snapshot
    del_man = client.delete(f"/api/v1/accounts/{acc_id}/snapshots/{s1['id']}", headers=h)
    assert del_man.status_code == 204
    assert client.get(f"/api/v1/accounts/{acc_id}/snapshots").json()["total"] == 1
    assert {"account.snapshot_recorded", "account.snapshot_deleted"} <= set(actions(db))

    # Ownership isolation
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get(f"/api/v1/accounts/{acc_id}/snapshots").status_code == 404
        assert bob.get(f"/api/v1/accounts/{acc_id}/analytics").status_code == 404
        assert (
            bob.post(
                f"/api/v1/accounts/{acc_id}/snapshots", json={"followers": 10}, headers=csrf(bob)
            ).status_code
            == 404
        )


# -------------------------------------------------------------------------------------------------
# 2. Account Analytics: Trust Priority, 30d Growth, Median ER (Null Views Excluded), Cadence, Alerts
# -------------------------------------------------------------------------------------------------


def test_account_analytics_trust_priority_growth_median_er_cadence_and_anomalies(
    client: TestClient, db: Database
) -> None:
    h = csrf(client)
    x_acc_id = client.post(
        "/api/v1/accounts",
        json={"platform_code": "x", "display_name": "Main X", "handle": "@main_x", "cadence": "每周 3 篇"},
        headers=h,
    ).json()["id"]
    bili_acc_id = client.post(
        "/api/v1/accounts",
        json={"platform_code": "bilibili", "display_name": "Bili Lab", "handle": "bili_1"},
        headers=h,
    ).json()["id"]
    zhihu_acc_id = client.post(
        "/api/v1/accounts",
        json={"platform_code": "zhihu", "display_name": "Dormant Zhihu", "handle": "zh_1"},
        headers=h,
    ).json()["id"]

    today = _local_today()
    now = utcnow()

    with db.session() as session:
        # Main X:
        # - Day -34 (nearest prior to -30d): followers = 1000
        # - Day -2: manual=1200 vs import=1250 -> import wins
        # - Today: manual=1300, import=1320, mcp=1350, api=1400 -> api wins (api > mcp > import > manual)
        session.add_all(
            [
                AccountSnapshot(
                    account_id=uuid.UUID(x_acc_id),
                    captured_on=today - timedelta(days=34),
                    followers=1000,
                    source="manual",
                ),
                AccountSnapshot(
                    account_id=uuid.UUID(x_acc_id),
                    captured_on=today - timedelta(days=2),
                    followers=1200,
                    source="manual",
                ),
                AccountSnapshot(
                    account_id=uuid.UUID(x_acc_id),
                    captured_on=today - timedelta(days=2),
                    followers=1250,
                    source="import",
                ),
                AccountSnapshot(
                    account_id=uuid.UUID(x_acc_id),
                    captured_on=today,
                    followers=1300,
                    source="manual",
                ),
                AccountSnapshot(
                    account_id=uuid.UUID(x_acc_id),
                    captured_on=today,
                    followers=1320,
                    source="import",
                ),
                AccountSnapshot(
                    account_id=uuid.UUID(x_acc_id),
                    captured_on=today,
                    followers=1350,
                    source="mcp",
                ),
                AccountSnapshot(
                    account_id=uuid.UUID(x_acc_id),
                    captured_on=today,
                    followers=1400,
                    likes_total=5000,
                    source="api",
                ),
            ]
        )
        # Bili Lab: 8 consecutive snapshot days declining (7 drops -> triggers follower_decline_7d!)
        for offset in range(7, -1, -1):
            session.add(
                AccountSnapshot(
                    account_id=uuid.UUID(bili_acc_id),
                    captured_on=today - timedelta(days=offset),
                    followers=2000 - (7 - offset) * 15,
                    source="mcp",
                )
            )
        # Dormant Zhihu: latest snapshot 10 days ago (missing_snapshots >7d) & base=0 -> growth_rate None
        session.add_all(
            [
                AccountSnapshot(
                    account_id=uuid.UUID(zhihu_acc_id),
                    captured_on=today - timedelta(days=35),
                    followers=0,
                    source="manual",
                ),
                AccountSnapshot(
                    account_id=uuid.UUID(zhihu_acc_id),
                    captured_on=today - timedelta(days=10),
                    followers=50,
                    source="manual",
                ),
            ]
        )
        session.commit()

    # Publish 4 posts in last 30d on Main X (3 with views: ER 0.02, 0.05, 0.50; 1 missing views excluded!)
    for idx, (views, likes, days_ago) in enumerate(
        [(1000, 20, 3), (1000, 50, 5), (1000, 500, 10), (None, 999, 2)]
    ):
        cid = approved_content(client, body=f"post {idx}")
        tid = published(client, db, cid, "x", f"xpost-{idx}", now - timedelta(days=days_ago))
        metrics_body: dict[str, Any] = {"likes": likes}
        if views is not None:
            metrics_body["views"] = views
        assert record(client, tid, **metrics_body).status_code == 201

    # Also publish 1 older post (>14 days ago) on Dormant Zhihu so it triggers inactive_publish
    zh_cid = client.post(
        "/api/v1/contents",
        json={"content_type": "article", "title": "Old Zhihu", "platforms": ["zhihu"]},
        headers=h,
    ).json()["id"]
    client.put(
        f"/api/v1/contents/{zh_cid}/variants/zhihu",
        json={"title": "Old Zhihu", "body": "Long article body"},
        headers={**h, "If-Match": "0"},
    )
    client.post(f"/api/v1/contents/{zh_cid}/variants/zhihu/approve", headers={**h, "If-Match": "1"})
    published(client, db, zh_cid, "zhihu", "zh-old", now - timedelta(days=20))

    # Multi-account analytics
    resp = client.get("/api/v1/analytics/accounts", params={"days": 45})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    by_id = {item["card"]["account_id"]: item for item in data["accounts"]}

    # Main X checks
    x_item = by_id[x_acc_id]
    x_card = x_item["card"]
    assert x_card["cadence"] == "每周 3 篇"
    assert x_card["current_followers"] == 1400
    assert x_card["followers_30d_ago"] == 1000
    assert x_card["net_gain_30d"] == 400
    assert x_card["growth_rate_30d"] == pytest.approx(0.4)
    assert x_card["latest_source"] == "api"
    assert x_card["posts_last_30d"] == 4
    # Median of [0.02, 0.05, 0.50] = 0.05 (null-views post excluded; mean would have been 0.19)
    assert x_card["median_er_last_30d"] == pytest.approx(0.05)
    series_by_day = {pt["captured_on"]: pt for pt in x_item["series"]}
    assert series_by_day[(today - timedelta(days=2)).isoformat()]["source"] == "import"
    assert series_by_day[(today - timedelta(days=2)).isoformat()]["followers"] == 1250
    assert series_by_day[today.isoformat()]["source"] == "api"
    assert series_by_day[today.isoformat()]["followers"] == 1400
    assert sum(w["posts"] for w in x_item["weekly_cadence"]) >= 4
    assert x_item["alerts"] == []

    # Bili Lab: 7 consecutive snapshot drops -> follower_decline_7d; no prior posts -> no inactive_publish
    bili_codes = {a["code"] for a in by_id[bili_acc_id]["alerts"]}
    assert bili_codes == {"follower_decline_7d"}

    # Dormant Zhihu: growth_rate_30d is None (base == 0), inactive_publish + missing_snapshots triggered
    zh_item = by_id[zhihu_acc_id]
    assert zh_item["card"]["net_gain_30d"] == 50
    assert zh_item["card"]["growth_rate_30d"] is None
    zh_codes = {a["code"] for a in zh_item["alerts"]}
    assert zh_codes == {"inactive_publish", "missing_snapshots"}

    # Single-account analytics endpoint matches
    single = client.get(f"/api/v1/accounts/{x_acc_id}/analytics", params={"days": 45})
    assert single.status_code == 200, single.text
    assert single.json()["card"]["current_followers"] == 1400
    assert single.json()["card"]["median_er_last_30d"] == pytest.approx(0.05)


# -------------------------------------------------------------------------------------------------
# 3. Automated Account Collection (1h Interval, 3-Fail Backoff, Webhook, Zero DB Session in I/O)
# -------------------------------------------------------------------------------------------------


def test_account_collection_x_api_1h_interval_3fail_backoff_webhook_and_zero_db_io(
    client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracker = _SessionTracker(db, monkeypatch)
    _stub_webhook_deliver(monkeypatch)
    mock_x = _MockXCollectServer(tracker=tracker)
    try:
        acc_id, ch_id = _create_x_api_setup(client, mock_x)
        _register_metrics_webhook(client)
        h = csrf(client)

        # 1. Daily tick enqueues metrics.collect_account for the active default-collect account
        collection_flows.schedule_account_collection(db)
        with db.read_session() as session:
            enqueued = list(session.scalars(select(Job).where(Job.type == "metrics.collect_account")))
        assert len(enqueued) == 1
        assert enqueued[0].payload["account_id"] == acc_id

        # Re-running the daily tick on the same day takes ZERO SQLite write locks!
        tick_writes = 0

        def _count_tick_write(_conn: Any) -> None:
            nonlocal tick_writes
            tick_writes += 1

        event.listen(db.engine, "begin", _count_tick_write)
        try:
            collection_flows.schedule_account_collection(db)
        finally:
            event.remove(db.engine, "begin", _count_tick_write)
        if db.dialect == "sqlite":
            assert tick_writes == 0

        # 2. Run the worker job: zero DB sessions held during GET /2/users/me
        run_jobs(db)
        assert mock_x.me_calls == 1
        assert any(label == "GET /2/users/me" for label, _ in tracker.observations)
        assert all(active == 0 for _, active in tracker.observations)

        # Snapshot persisted with missing reads_total/collects_total kept None
        snaps = client.get(f"/api/v1/accounts/{acc_id}/snapshots").json()["items"]
        assert len(snaps) == 1
        assert snaps[0]["source"] == "api"
        assert snaps[0]["followers"] == 4200
        assert snaps[0]["following"] == 180
        assert snaps[0]["posts_count"] == 312
        assert snaps[0]["likes_total"] == 8900
        assert snaps[0]["reads_total"] is None
        assert snaps[0]["collects_total"] is None

        # Webhook metrics.collected job was enqueued (scope=account, no secrets)
        with db.read_session() as session:
            wh_jobs = list(session.scalars(select(Job).where(Job.type == "webhook.deliver")))
        assert any(
            j.payload.get("event") == "metrics.collected"
            and j.payload["payload"]["data"]["scope"] == "account"
            and j.payload["payload"]["data"]["account_id"] == acc_id
            for j in wh_jobs
        )

        # 3. Minimum 1-hour interval blocks immediate re-collect unless force=True
        blocked = client.post(f"/api/v1/accounts/{acc_id}/collect", headers=h)
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "COLLECT_RATE_LIMITED"
        assert mock_x.me_calls == 1

        # force=True bypasses the 1h cooldown and updates today's api snapshot
        mock_x.me_metrics["followers_count"] = 4350
        forced = client.post(f"/api/v1/accounts/{acc_id}/collect", json={"force": True}, headers=h)
        assert forced.status_code == 200, forced.text
        assert forced.json()["collected"] is True
        assert forced.json()["snapshot"]["followers"] == 4350
        assert mock_x.me_calls == 2

        # 4. Backoff after 3 consecutive failures (1h -> 1h -> 2h -> 4h -> ... -> 24h cap)
        assert collection_service.backoff_interval(0) == timedelta(hours=1)
        assert collection_service.backoff_interval(2) == timedelta(hours=1)
        assert collection_service.backoff_interval(3) == timedelta(hours=2)
        assert collection_service.backoff_interval(4) == timedelta(hours=4)
        assert collection_service.backoff_interval(5) == timedelta(hours=8)
        assert collection_service.backoff_interval(6) == timedelta(hours=16)
        assert collection_service.backoff_interval(7) == timedelta(hours=24)
        assert collection_service.backoff_interval(12) == timedelta(hours=24)

        mock_x.me_status = 503
        for expected_fails in (1, 2, 3):
            res = client.post(f"/api/v1/accounts/{acc_id}/collect", json={"force": True}, headers=h)
            assert res.status_code == 200
            assert res.json()["collected"] is False
            assert res.json()["consecutive_failures"] == expected_fails

        # Simulate 90 minutes elapsing: > 1h normal interval, but < 2h backoff after 3 failures!
        _shift_account_collect_history(db, acc_id, timedelta(minutes=90))

        still_backed_off = client.post(f"/api/v1/accounts/{acc_id}/collect", headers=h)
        assert still_backed_off.status_code == 429
        details = still_backed_off.json()["error"]["details"]
        assert details["consecutive_failures"] == 3
        assert details["retry_after_s"] > 0

        # Simulate another 40 minutes elapsing (total 130m > 2h backoff): succeeds once upstream recovers
        _shift_account_collect_history(db, acc_id, timedelta(minutes=40))

        mock_x.me_status = 200
        mock_x.me_metrics["followers_count"] = 4400
        recovered = client.post(f"/api/v1/accounts/{acc_id}/collect", headers=h)
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["collected"] is True
        assert recovered.json()["consecutive_failures"] == 0
        assert recovered.json()["snapshot"]["followers"] == 4400

        # Manual account without collecting channel returns 422 NO_COLLECT_CHANNEL
        manual_acc = account(client, "zhihu", "manual-only")
        no_ch = client.post(f"/api/v1/accounts/{manual_acc}/collect", headers=h)
        assert no_ch.status_code == 422 and no_ch.json()["error"]["code"] == "NO_COLLECT_CHANNEL"
    finally:
        mock_x.close()


# -------------------------------------------------------------------------------------------------
# 4. Automated Post Collection: D+1/D+7/D+30 Scheduling, Window Tolerances, Catch-Up & MCP
# -------------------------------------------------------------------------------------------------


def test_post_collection_scheduling_window_classification_catchup_and_mcp(
    client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracker = _SessionTracker(db, monkeypatch)
    _stub_webhook_deliver(monkeypatch)
    mock_x = _MockXCollectServer(tracker=tracker)
    mock_mcp = _MockMcpCollectServer(tracker=tracker, platform="bilibili")
    try:
        x_acc_id, x_ch_id = _create_x_api_setup(client, mock_x)
        _register_metrics_webhook(client)
        h = csrf(client)

        # 1. Publish a post through X API -> transitions to success -> auto-enqueues d1, d7, d30!
        cid = approved_content(client, body="Hello X automated metrics")
        job_resp = publish(
            client,
            {
                "content_id": cid,
                "targets": [{"platform": "x", "account_id": x_acc_id, "channel_id": x_ch_id}],
            },
            key="x-auto-post-1",
        )
        assert job_resp.status_code == 201, job_resp.text
        job_id = job_resp.json()["id"]
        run_jobs(db)
        tid = target_of(client, job_id)["id"]
        confirm = client.post(f"/api/v1/publish-targets/{tid}/confirm", headers=h)
        assert confirm.status_code == 200, confirm.text
        run_jobs(db)

        tgt = client.get(f"/api/v1/publish-targets/{tid}").json()
        assert tgt["state"] == "success" and tgt["external_id"] == "9001"

        with db.read_session() as session:
            post_jobs = list(
                session.scalars(select(Job).where(Job.type == "metrics.collect_post").order_by(Job.run_after))
            )
        assert [j.payload["window_kind"] for j in post_jobs] == ["d1", "d7", "d30"]
        assert {j.idempotency_key for j in post_jobs} == {
            f"metrics.collect_post:{tid}:d1",
            f"metrics.collect_post:{tid}:d7",
            f"metrics.collect_post:{tid}:d30",
        }

        # 2. Run metrics.collect_post inside D+1 (26h), D+7 (7d 4h), D+30 (31d), and outside (40d -> custom)
        for elapsed, expected_window in [
            (timedelta(hours=26), "d1"),
            (timedelta(days=7, hours=4), "d7"),
            (timedelta(days=31), "d30"),
            (timedelta(days=40), "custom"),
        ]:
            with db.session() as session:
                session.execute(
                    update(PublishTarget)
                    .where(PublishTarget.id == uuid.UUID(tid))
                    .values(published_at=utcnow() - elapsed)
                )
                session.commit()
            snap = asyncio.run(collection_flows.collect_post(db, uuid.UUID(tid)))
            assert snap is not None
            assert snap.window_kind == expected_window
            assert snap.source == "api"
            assert snap.views == 5000 and snap.likes == 210 and snap.shares == 15 and snap.saves == 44

        # Zero DB sessions held during every GET /2/tweets/* call
        assert any(label.startswith("GET /2/tweets/") for label, _ in tracker.observations)
        assert all(active == 0 for _, active in tracker.observations)

        # metrics.collected webhook emitted for post scope
        with db.read_session() as session:
            wh_jobs = list(session.scalars(select(Job).where(Job.type == "webhook.deliver")))
        assert any(
            j.payload.get("event") == "metrics.collected"
            and j.payload["payload"]["data"]["scope"] == "post"
            and j.payload["payload"]["data"]["target_id"] == tid
            for j in wh_jobs
        )

        # 3. MCP channel + daily catch-up tick for a target that missed D+1 (published 48h ago)
        bili_acc = client.post(
            "/api/v1/accounts",
            json={"platform_code": "bilibili", "display_name": "Bili MCP", "handle": "bili_mcp"},
            headers=h,
        ).json()["id"]
        mcp_ch = client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Bili MCP",
                "config_public": {
                    "transport": "http",
                    "url": mock_mcp.url,
                    "allow_private_network": True,
                    "platform": "bilibili",
                    "tool_map": {
                        "account_profile": "get_profile",
                        "post_metrics": "get_post_metrics",
                    },
                },
            },
            headers=h,
        ).json()["channel"]["id"]
        client.post(
            f"/api/v1/channels/{mcp_ch}/accounts",
            json={"account_ids": [bili_acc], "is_default_publish": False, "is_default_collect": True},
            headers=h,
        )

        # Publish via manual channel 48h ago (D+1 window closed 12h ago, no snapshots yet)
        bili_cid = client.post(
            "/api/v1/contents",
            json={"content_type": "dynamic", "title": "Bili Catchup", "platforms": ["bilibili"]},
            headers=h,
        ).json()["id"]
        client.put(
            f"/api/v1/contents/{bili_cid}/variants/bilibili",
            json={"body": "Bilibili dynamic body"},
            headers={**h, "If-Match": "0"},
        )
        client.post(f"/api/v1/contents/{bili_cid}/variants/bilibili/approve", headers={**h, "If-Match": "1"})
        bili_tid = published(client, db, bili_cid, "bilibili", "bili-48h", utcnow() - timedelta(hours=48))
        # Clear any future d7/d30 jobs to test the daily catch-up tick specifically
        with db.session() as session:
            session.execute(
                update(PublishTarget)
                .where(PublishTarget.id == uuid.UUID(bili_tid))
                .values(post_url="https://www.bilibili.com/video/BV1xx411c7mD")
            )
            session.commit()

        # Run catch-up tick: should enqueue :custom:{today} for bili_tid!
        collection_flows.schedule_post_collection_catchup(db)
        today_str = _local_today().isoformat()
        with db.read_session() as session:
            catchup = session.scalar(
                select(Job).where(
                    Job.idempotency_key == f"metrics.collect_post:{bili_tid}:custom:{today_str}"
                )
            )
        assert catchup is not None
        make_due(db)
        # Run only the catch-up job
        asyncio.run(collection_flows.collect_post(db, uuid.UUID(bili_tid)))
        bili_snaps = client.get(f"/api/v1/posts/{bili_tid}/metrics").json()
        assert len(bili_snaps) == 1
        assert bili_snaps[0]["source"] == "mcp" and bili_snaps[0]["window_kind"] == "custom"
        assert bili_snaps[0]["views"] == 10000 and bili_snaps[0]["saves"] == 190
        assert any(
            tool == "get_post_metrics" and args["remote_id"] == "BV1xx411c7mD"
            for tool, args in mock_mcp.calls
        )

        # MCP account collection also works and keeps missing collects_total as None
        mcp_collect = client.post(f"/api/v1/accounts/{bili_acc}/collect", headers=h)
        assert mcp_collect.status_code == 200, mcp_collect.text
        assert mcp_collect.json()["collected"] is True
        assert mcp_collect.json()["snapshot"]["source"] == "mcp"
        assert mcp_collect.json()["snapshot"]["followers"] == 12800
        assert mcp_collect.json()["snapshot"]["collects_total"] is None
    finally:
        mock_x.close()
        mock_mcp.close()


def test_idle_collection_ticks_take_zero_sqlite_write_locks(db: Database) -> None:
    """When idle (no active collecting accounts or already enqueued today), worker ticks stay 100%
    read-only and never open a SQLite BEGIN IMMEDIATE transaction."""
    write_begins = 0

    def count_begin(_conn: Any) -> None:
        nonlocal write_begins
        write_begins += 1

    event.listen(db.engine, "begin", count_begin)
    try:
        asyncio.run(Worker(db).run_ticks())
    finally:
        event.remove(db.engine, "begin", count_begin)

    if db.dialect == "sqlite":
        assert write_begins == 0


# -------------------------------------------------------------------------------------------------
# 5. 3-Step CSV Import & Rollback (UTF-8 BOM, GBK, Delimiters, Preview Overwrite, Critical Rollback)
# -------------------------------------------------------------------------------------------------


def test_csv_import_utf8_bom_gbk_delimiters_preview_commit_and_rollback_preserves_overwritten(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    acc_id = account(client, "xiaohongshu", "xhs_creator")
    h = csrf(client)
    today = _local_today()
    d1 = (today - timedelta(days=4)).isoformat()
    d2 = (today - timedelta(days=3)).isoformat()
    d3 = (today - timedelta(days=2)).isoformat()
    d4 = (today - timedelta(days=1)).isoformat()

    # Pre-seed a manual snapshot on d3 (must never be touched by import or rollback)
    man = client.post(
        f"/api/v1/accounts/{acc_id}/snapshots",
        json={"captured_on": d3, "followers": 300},
        headers=h,
    )
    assert man.status_code == 201

    # --- Batch 1: GBK-encoded Chinese CSV with semicolon delimiter ---
    csv_b1_text = f"日期;粉丝数;获赞数;阅读总量\n{d1};1,000;5000;-\n{d2};2000;8000;\n"
    csv_b1_bytes = csv_b1_text.encode("gbk")
    up1 = client.post(
        "/api/v1/imports/csv",
        files={"file": ("../unsafe/xhs_growth_gbk.csv", csv_b1_bytes, "text/csv")},
        data={"account_id": acc_id},
        headers=h,
    )
    assert up1.status_code == 201, up1.text
    u1 = up1.json()
    b1_id = u1["import_id"]
    assert u1["file_name"] == "xhs_growth_gbk.csv"  # path traversal stripped
    assert u1["encoding"] == "gb18030"
    assert u1["delimiter"] == ";"
    assert u1["guessed_kind"] == "account_snapshots"
    assert u1["guessed_mapping"]["日期"] == "captured_on"
    assert u1["guessed_mapping"]["粉丝数"] == "followers"
    assert u1["guessed_mapping"]["获赞数"] == "likes_total"
    assert u1["guessed_mapping"]["阅读总量"] == "reads_total"

    # Cannot commit before preview
    premature = client.post(f"/api/v1/imports/{b1_id}/commit", headers=h)
    assert premature.status_code == 409 and premature.json()["error"]["code"] == "IMPORT_NOT_PREVIEWED"

    prev1 = client.post(
        f"/api/v1/imports/{b1_id}/preview",
        json={"kind": "account_snapshots", "mapping": u1["guessed_mapping"], "account_id": acc_id},
        headers=h,
    )
    assert prev1.status_code == 200, prev1.text
    p1 = prev1.json()
    assert p1["status"] == "previewed"
    assert (p1["rows_total"], p1["create_count"], p1["overwrite_count"], p1["error_count"]) == (2, 2, 0, 0)
    # Missing cells stay None, never 0
    assert p1["preview_rows"][0]["values"]["followers"] == 1000
    assert p1["preview_rows"][0]["values"]["reads_total"] is None

    com1 = client.post(f"/api/v1/imports/{b1_id}/commit", headers=h)
    assert com1.status_code == 200, com1.text
    c1 = com1.json()
    assert c1["status"] == "committed" and c1["rows_created"] == 2 and c1["rows_updated"] == 0
    assert not (tmp_path / "imports" / f"{b1_id}.csv").exists()  # staged file cleaned up

    # --- Batch 2: UTF-8 BOM + tab delimiter, overwrites d2 (Batch 1), creates d3 & d4, + 1 error row ---
    csv_b2_text = (
        "日期\t粉丝数\t获赞数\n"
        f"{d2}\t2500\t9500\n"  # overwrites Batch 1's d2!
        f"{d3}\t3500\t12000\n"  # new source='import' row on d3 (coexists with manual d3!)
        f"{d4}\t4000\t15000\n"  # new row on d4
        f"{d4}\t4100\t15500\n"  # in-batch duplicate date -> last valid row wins without PG conflict error!
        f"{(today + timedelta(days=3)).isoformat()}\t9999\t0\n"  # future date error
    )
    csv_b2_bytes = b"\xef\xbb\xbf" + csv_b2_text.encode("utf-8")
    up2 = client.post(
        "/api/v1/imports/csv",
        files={"file": ("batch2.tsv", csv_b2_bytes, "text/csv")},
        headers=h,
    )
    assert up2.status_code == 201, up2.text
    u2 = up2.json()
    b2_id = u2["import_id"]
    assert u2["encoding"] == "utf-8-sig" and u2["delimiter"] == "\t"

    prev2 = client.post(
        f"/api/v1/imports/{b2_id}/preview",
        json={"kind": "account_snapshots", "mapping": u2["guessed_mapping"], "account_id": acc_id},
        headers=h,
    )
    assert prev2.status_code == 200, prev2.text
    p2 = prev2.json()
    assert p2["rows_total"] == 5
    assert p2["overwrite_count"] == 2  # d2 (existing DB row) + second d4 (in-file duplicate)
    assert p2["create_count"] == 2  # d3 + first d4
    assert p2["error_count"] == 1  # future date
    assert p2["preview_rows"][0]["status"] == "overwrite" and p2["preview_rows"][0]["existing_id"] is not None
    assert p2["preview_rows"][1]["status"] == "create"
    assert p2["preview_rows"][4]["status"] == "error"

    # Rejects when skip_errors=False
    strict = client.post(f"/api/v1/imports/{b2_id}/commit", json={"skip_errors": False}, headers=h)
    assert strict.status_code == 422 and strict.json()["error"]["code"] == "IMPORT_HAS_ERRORS"

    # Commits valid rows when skip_errors=True (default)
    com2 = client.post(f"/api/v1/imports/{b2_id}/commit", headers=h)
    assert com2.status_code == 200, com2.text
    c2 = com2.json()
    assert c2["status"] == "committed"
    assert c2["rows_created"] == 2 and c2["rows_updated"] == 1 and c2["rows_skipped"] == 1

    # CRITICAL ROLLBACK INVARIANT CHECK (before rollback):
    # d2 was overwritten with followers=2500, but MUST keep import_id == b1_id (NOT b2_id)!
    with db.read_session() as session:
        snaps_map = {
            (s.captured_on.isoformat(), s.source): s
            for s in session.scalars(
                select(AccountSnapshot).where(AccountSnapshot.account_id == uuid.UUID(acc_id))
            )
        }
    assert snaps_map[(d1, "import")].import_id == uuid.UUID(b1_id)
    assert snaps_map[(d2, "import")].followers == 2500
    assert snaps_map[(d2, "import")].import_id == uuid.UUID(b1_id)  # preserved!
    assert snaps_map[(d3, "import")].import_id == uuid.UUID(b2_id)
    assert snaps_map[(d4, "import")].followers == 4100  # last duplicate row won
    assert snaps_map[(d4, "import")].import_id == uuid.UUID(b2_id)
    assert snaps_map[(d3, "manual")].followers == 300

    # Rollback Batch 2: deletes ONLY d3(import) & d4(import); keeps d1, overwritten d2 (2500), and d3(manual)
    rb2 = client.post(f"/api/v1/imports/{b2_id}/rollback", headers=h)
    assert rb2.status_code == 200, rb2.text
    assert rb2.json()["status"] == "rolled_back" and rb2.json()["rows_deleted"] == 2

    with db.read_session() as session:
        after_rb = {
            (s.captured_on.isoformat(), s.source): s
            for s in session.scalars(
                select(AccountSnapshot).where(AccountSnapshot.account_id == uuid.UUID(acc_id))
            )
        }
    assert set(after_rb) == {(d1, "import"), (d2, "import"), (d3, "manual")}
    assert (
        after_rb[(d2, "import")].followers == 2500
    )  # overwritten value stays, pre-existing row NOT deleted!
    assert after_rb[(d3, "manual")].followers == 300
    assert {"import.committed", "import.rolled_back"} <= set(actions(db))

    # Double rollback refused
    assert client.post(f"/api/v1/imports/{b2_id}/rollback", headers=h).status_code == 409

    # GET /imports & GET /imports/{id} + ownership isolation
    listed = client.get("/api/v1/imports").json()
    assert listed["total"] == 2
    detail = client.get(f"/api/v1/imports/{b2_id}").json()
    assert detail["status"] == "rolled_back" and detail["rolled_back_at"] is not None

    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get("/api/v1/imports").json()["total"] == 0
        assert bob.get(f"/api/v1/imports/{b2_id}").status_code == 404


def test_csv_import_post_metrics_preview_limit_and_rollback(client: TestClient, db: Database) -> None:
    account(client, "x", "ana")
    h = csrf(client)
    ten_days_ago = utcnow() - timedelta(days=10)
    cid1 = approved_content(client, body="Post 1")
    cid2 = approved_content(client, body="Post 2")
    tid1 = published(client, db, cid1, "x", "p1", ten_days_ago)
    tid2 = published(client, db, cid2, "x", "p2", ten_days_ago)
    url1 = client.get(f"/api/v1/publish-targets/{tid1}").json()["post_url"]
    url2 = client.get(f"/api/v1/publish-targets/{tid2}").json()["post_url"]

    # Batch 1: imports D+7 for Post 1 (12 rows CSV with 10 unknown URLs to also test 10-row preview cap!)
    d7_ts = (ten_days_ago + timedelta(days=7, hours=2)).isoformat()
    lines = ["链接,采集时间,播放量,点赞,评论,转发,收藏"]
    lines.append(f"{url1},{d7_ts},1000,50,5,2,10")
    for i in range(11):
        lines.append(f"https://example.com/missing/{i},{d7_ts},100,1,0,0,0")
    csv1 = "\n".join(lines).encode("utf-8")

    up1 = client.post("/api/v1/imports/csv", files={"file": ("posts1.csv", csv1, "text/csv")}, headers=h)
    assert up1.status_code == 201, up1.text
    u1 = up1.json()
    assert u1["guessed_kind"] == "post_metrics"
    assert u1["guessed_mapping"]["播放量"] == "views"
    assert u1["guessed_mapping"]["点赞"] == "likes"

    prev1 = client.post(
        f"/api/v1/imports/{u1['import_id']}/preview",
        json={"kind": "post_metrics", "mapping": u1["guessed_mapping"]},
        headers=h,
    )
    assert prev1.status_code == 200, prev1.text
    p1 = prev1.json()
    assert p1["rows_total"] == 12
    assert len(p1["preview_rows"]) == 10  # capped at 10 preview rows
    assert p1["create_count"] == 1 and p1["error_count"] == 11

    com1 = client.post(f"/api/v1/imports/{u1['import_id']}/commit", headers=h)
    assert com1.status_code == 200 and com1.json()["rows_created"] == 1

    # Batch 2: overwrites Post 1 D+7 (views=1500) and creates Post 2 D+7 (views=2000)
    csv2 = (f"链接,采集时间,播放量,点赞\n{url1},{d7_ts},1500,80\n{url2},{d7_ts},2000,120\n").encode()
    up2 = client.post("/api/v1/imports/csv", files={"file": ("posts2.csv", csv2, "text/csv")}, headers=h)
    u2 = up2.json()
    prev2 = client.post(
        f"/api/v1/imports/{u2['import_id']}/preview",
        json={"kind": "post_metrics", "mapping": u2["guessed_mapping"]},
        headers=h,
    ).json()
    assert prev2["overwrite_count"] == 1 and prev2["create_count"] == 1
    assert prev2["preview_rows"][0]["status"] == "overwrite"
    assert prev2["preview_rows"][1]["status"] == "create"

    com2 = client.post(f"/api/v1/imports/{u2['import_id']}/commit", headers=h).json()
    assert com2["rows_created"] == 1 and com2["rows_updated"] == 1

    # Rollback Batch 2 -> Post 2's created snapshot deleted; Post 1's overwritten snapshot kept (views=1500)
    rb2 = client.post(f"/api/v1/imports/{u2['import_id']}/rollback", headers=h).json()
    assert rb2["status"] == "rolled_back" and rb2["rows_deleted"] == 1

    p1_snaps = client.get(f"/api/v1/posts/{tid1}/metrics").json()
    p2_snaps = client.get(f"/api/v1/posts/{tid2}/metrics").json()
    assert len(p1_snaps) == 1 and p1_snaps[0]["views"] == 1500 and p1_snaps[0]["window_kind"] == "d7"
    assert p1_snaps[0]["import_id"] == u1["import_id"]
    assert p2_snaps == []


def test_csv_upload_rejects_oversized_and_binary_files(client: TestClient) -> None:
    h = csrf(client)
    # UTF-16 BOM CSV is detected and decoded cleanly
    utf16_csv = "date,followers\n2026-12-01,512\n".encode("utf-16")
    u16 = client.post(
        "/api/v1/imports/csv",
        files={"file": ("utf16.csv", utf16_csv, "text/csv")},
        headers=h,
    )
    assert u16.status_code == 201 and u16.json()["encoding"] == "utf-16"
    assert u16.json()["guessed_mapping"] == {"date": "captured_on", "followers": "followers"}

    # Binary / NUL bytes rejected
    bad = client.post(
        "/api/v1/imports/csv",
        files={"file": ("fake.csv", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "text/csv")},
        headers=h,
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_CSV_ENCODING"

    # > 10 MiB rejected with 413
    big = b"date,followers\n" + (b"2026-12-01,100\n" * 750_000)  # ~11.25 MiB
    too_big = client.post(
        "/api/v1/imports/csv",
        files={"file": ("huge.csv", big, "text/csv")},
        headers=h,
    )
    assert too_big.status_code == 413


# -------------------------------------------------------------------------------------------------
# 6. Verifier Regression Tests (Must-Fix #1-#4 + Minor)
# -------------------------------------------------------------------------------------------------


def test_csv_regressions_handle_platform_mismatch_csv_error_bigint_and_step1_carryover(
    client: TestClient, db: Database
) -> None:
    x_acc = account(client, "x", "x_main")
    h = csrf(client)
    today = _local_today()
    d1 = (today - timedelta(days=2)).isoformat()
    d2 = (today - timedelta(days=1)).isoformat()

    # 1. Unmatched account_handle & mismatched platform_code NEVER silently write to default_account
    csv_mixed = (
        "日期,账号,平台,粉丝数\n"
        f"{d1},typo_unknown_handle,x,500\n"
        f"{d2},,zhihu,600\n"
        f"{d2},x_main,x,9223372036854775808\n"  # > signed 64-bit MAX_BIGINT
    ).encode()
    up = client.post(
        "/api/v1/imports/csv",
        files={"file": ("mixed.csv", csv_mixed, "text/csv")},
        data={"account_id": x_acc},
        headers=h,
    )
    assert up.status_code == 201, up.text
    imp_id = up.json()["import_id"]

    # Step 2 omits account_id & platform_code -> MUST inherit Step 1's account_id (not wipe to None!)
    prev = client.post(
        f"/api/v1/imports/{imp_id}/preview",
        json={
            "kind": "account_snapshots",
            "mapping": {
                "日期": "captured_on",
                "账号": "account_handle",
                "平台": "platform_code",
                "粉丝数": "followers",
            },
        },
        headers=h,
    )
    assert prev.status_code == 200, prev.text
    p = prev.json()
    assert p["error_count"] == 3 and p["valid_count"] == 0
    assert "not found" in p["preview_rows"][0]["error"]
    assert "does not match account platform" in p["preview_rows"][1]["error"]
    assert "64-bit integer" in p["preview_rows"][2]["error"]
    # Batch retained Step 1's account_id!
    assert client.get(f"/api/v1/imports/{imp_id}").json()["account_id"] == x_acc

    # Explicit null in Step 2 clears batch.account_id
    prev_clear = client.post(
        f"/api/v1/imports/{imp_id}/preview",
        json={
            "kind": "account_snapshots",
            "mapping": {"日期": "captured_on", "粉丝数": "followers"},
            "account_id": None,
        },
        headers=h,
    )
    assert prev_clear.status_code == 200
    assert client.get(f"/api/v1/imports/{imp_id}").json()["account_id"] is None

    # 2. Step 1 account_id carryover enables committing valid rows when Step 2 omits account_id
    valid_csv = f"日期,粉丝数\n{d1},777\n".encode()
    up_ok = client.post(
        "/api/v1/imports/csv",
        files={"file": ("carry.csv", valid_csv, "text/csv")},
        data={"account_id": x_acc, "platform_code": "x"},
        headers=h,
    )
    assert up_ok.status_code == 201
    carry_id = up_ok.json()["import_id"]
    prev_ok = client.post(
        f"/api/v1/imports/{carry_id}/preview",
        json={"kind": "account_snapshots", "mapping": {"日期": "captured_on", "粉丝数": "followers"}},
        headers=h,
    )
    assert prev_ok.status_code == 200 and prev_ok.json()["create_count"] == 1
    assert client.get(f"/api/v1/imports/{carry_id}").json()["account_id"] == x_acc
    assert client.get(f"/api/v1/imports/{carry_id}").json()["platform_code"] == "x"

    # 3. Malformed CSV triggering csv.Error (unclosed quote > 128 KiB field_size_limit) -> 422, not 500
    huge_quoted = b'date,followers\n"' + (b"a" * 200_000) + b"\n"
    bad_csv = client.post(
        "/api/v1/imports/csv",
        files={"file": ("broken.csv", huge_quoted, "text/csv")},
        headers=h,
    )
    assert bad_csv.status_code == 422 and bad_csv.json()["error"]["code"] == "INVALID_CSV"

    # 4. >64-bit integer rejected on manual POST /accounts/{id}/snapshots with 422
    ovf = client.post(
        f"/api/v1/accounts/{x_acc}/snapshots",
        json={"followers": (1 << 63)},
        headers=h,
    )
    assert ovf.status_code == 422


def test_collection_regressions_catchup_dedup_mcp_parse_no_retry_empty_cooldown_and_x_url(
    client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_webhook_deliver(monkeypatch)
    mock_x = _MockXCollectServer()
    mock_mcp = _MockMcpCollectServer(platform="bilibili")
    try:
        x_acc_id, _x_ch_id = _create_x_api_setup(client, mock_x, is_default_publish=False)
        h = csrf(client)

        # 1. extract_remote_id returns None for X URL without /status/<digits> (never raw URL)
        assert collection_service.extract_remote_id("x", None, "https://x.com/banyan_x") is None
        assert (
            collection_service.extract_remote_id("x", None, "https://x.com/banyan_x/status/12345") == "12345"
        )
        assert (
            collection_service.extract_remote_id("bilibili", None, "https://example.com/custom")
            == "https://example.com/custom"
        )

        # 2. Empty / all-null adapter response in collect_account records failure & enforces 1h cooldown
        mock_x.me_metrics = {}
        empty_res = client.post(f"/api/v1/accounts/{x_acc_id}/collect", headers=h)
        assert empty_res.status_code == 200
        assert empty_res.json()["collected"] is False
        assert empty_res.json()["consecutive_failures"] == 1
        # Immediate retry MUST be blocked by 1h cooldown (not bypassed!)
        cooldown = client.post(f"/api/v1/accounts/{x_acc_id}/collect", headers=h)
        assert cooldown.status_code == 429
        assert cooldown.json()["error"]["code"] == "COLLECT_RATE_LIMITED"
        assert cooldown.json()["error"]["details"]["consecutive_failures"] == 1

        # 3. post_catchup_due_items: 7.2-day-old post with missed d1 + already-queued d7 job
        # MUST NOT enqueue a duplicate :custom:{today} job!
        cid = approved_content(client, body="Catchup dedup post")
        tid = published(client, db, cid, "x", "dedup-d7", utcnow() - timedelta(days=7, hours=5))
        with db.session() as session:
            session.execute(
                update(PublishTarget)
                .where(PublishTarget.id == uuid.UUID(tid))
                .values(external_id="555001", post_url="https://x.com/banyan_x/status/555001")
            )
            jobs.enqueue(
                session,
                "metrics.collect_post",
                {"target_id": tid, "window_kind": "d7"},
                idempotency_key=f"metrics.collect_post:{tid}:d7",
                run_after=utcnow() + timedelta(hours=1),
            )
            session.commit()

        due = collection_service.post_catchup_due_items(db, timezone="Asia/Shanghai")
        assert all(item[0] != uuid.UUID(tid) for item in due)

        # 4. Non-retryable McpParseError in metrics.collect_post fails immediately (attempts=1, failed)
        bili_acc = client.post(
            "/api/v1/accounts",
            json={"platform_code": "bilibili", "display_name": "Bili Parse", "handle": "bili_parse"},
            headers=h,
        ).json()["id"]
        mcp_ch = client.post(
            "/api/v1/channels",
            json={
                "kind": "mcp",
                "name": "Bili Parse MCP",
                "config_public": {
                    "transport": "http",
                    "url": mock_mcp.url,
                    "allow_private_network": True,
                    "platform": "bilibili",
                    "tool_map": {"post_metrics": "get_post_metrics"},
                },
            },
            headers=h,
        ).json()["channel"]["id"]
        client.post(
            f"/api/v1/channels/{mcp_ch}/accounts",
            json={"account_ids": [bili_acc], "is_default_publish": False, "is_default_collect": True},
            headers=h,
        )
        bili_cid = client.post(
            "/api/v1/contents",
            json={"content_type": "dynamic", "title": "Parse Err", "platforms": ["bilibili"]},
            headers=h,
        ).json()["id"]
        client.put(
            f"/api/v1/contents/{bili_cid}/variants/bilibili",
            json={"body": "Bilibili body"},
            headers={**h, "If-Match": "0"},
        )
        client.post(f"/api/v1/contents/{bili_cid}/variants/bilibili/approve", headers={**h, "If-Match": "1"})
        bili_tid = published(client, db, bili_cid, "bilibili", "bili-parse", utcnow() - timedelta(days=2))

        class _BrokenMcpCollector:
            kind = "mcp"
            timeout_s = 5.0

            async def collect_account(self, request: Any = None) -> Any:
                return None

            async def collect_post(self, request: Any) -> Any:
                raise McpParseError("Malformed JSON from MCP server")

        monkeypatch.setattr(
            collection_flows,
            "_resolve_collector",
            lambda **_kwargs: (_BrokenMcpCollector(), False),
        )
        with db.session() as session:
            job_id = jobs.enqueue(
                session,
                "metrics.collect_post",
                {"target_id": bili_tid, "window_kind": "custom"},
                idempotency_key=f"metrics.collect_post:{bili_tid}:parse-test",
            )
            session.commit()
        assert asyncio.run(Worker(db).run_once()) is True
        with db.read_session() as session:
            finished_job = session.get(Job, job_id)
        assert finished_job is not None
        assert finished_job.state == "failed"  # NOT re-queued for retry!
        assert finished_job.attempts == 1
    finally:
        mock_x.close()
        mock_mcp.close()
