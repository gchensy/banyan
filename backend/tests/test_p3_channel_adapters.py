"""Offline contract and integration tests for P3 channel adapters (docs/05 §5.3–§5.4, docs/08 §5 & §8).

Covers:
- Base protocol extensions (``ReconcileResult``, ``DiscoveredTool``, ``DiscoveredAccount``,
  ``AccountSnapshotData``, ``PostMetricData``, ``optional_int``) and backward compatibility of
  ``ManualPublisher`` / ``ExtensionPublisher``.
- ``XApiChannel`` (``banyan/channels/x_api.py``): OAuth 2.0 Bearer + RFC 5849 OAuth 1.0a signing,
  ``health()``, ``fill()``, ``submit()`` (single, images, chunked video INIT/APPEND/FINALIZE/STATUS,
  threads + mid-thread partial stop, definite 4xx failure vs timeout/5xx/drop -> ``unknown``),
  ``reconcile()`` (HTML/t.co match, miss, false-positive guards), ``collect_account()``,
  ``collect_post()`` (missing metrics stay ``None``, never 0).
- ``McpClientChannel`` (``banyan/channels/mcp_client.py``): real Python subprocess ``stdio`` mock
  MCP server (handshake, env secret stripping, ``tools/list`` pagination, discovery, health, publish,
  metrics, timeout + guaranteed process cleanup, no ``shell=True``, container guard) and real local
  HTTP mock MCP server (JSON + SSE, ``Mcp-Session-Id``, redirect blocking, SSRF validation with
  default public-only and sidecar opt-in, per-channel concurrency <= 2, ``xiaohongshu`` high-risk
  publish refusal, parse-failure no-retry, publish timeout/disconnect -> ``unknown``).
"""

from __future__ import annotations

import asyncio
import http.server
import ipaddress
import json
import logging
import os
import sys
import textwrap
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from banyan.channels import (
    AccountCollectRequest,
    AccountMetrics,
    AccountSnapshotData,
    ChannelHealth,
    Collector,
    ExtensionPublisher,
    HealthResult,
    ManualPublisher,
    McpChannelConfig,
    McpClientChannel,
    McpParseError,
    McpSafetyError,
    McpTransportDisabledError,
    McpUrlError,
    PostCollectRequest,
    PostMetricData,
    PostMetrics,
    Publisher,
    ReconcileResult,
    SubmitResult,
    TargetSnapshot,
    XApiChannel,
    XApiError,
    XCredentials,
    XValidationError,
    build_oauth1_header,
    optional_int,
    validate_mcp_url,
)

# -------------------------------------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------------------------------------


def _x_target(
    *,
    body: str = "Hello Banyan on X!",
    content_type: str = "dynamic",
    thread: list[str] | None = None,
    extra: dict[str, Any] | None = None,
    media: list[dict[str, Any]] | None = None,
    media_paths: dict[str, str] | None = None,
    data_dir: str | None = None,
    account_handle: str | None = "@alice",
    remote_account_id: str | None = "1001",
    started_at: datetime | None = None,
    platform: str = "x",
) -> TargetSnapshot:
    payload: dict[str, Any] = {
        "platform": platform,
        "content_type": content_type,
        "title": "",
        "body": body,
        "tags": [],
        "extra": dict(extra or {}),
        "media": list(media or []),
    }
    if thread is not None:
        payload["thread"] = list(thread)
    return TargetSnapshot(
        target_id=uuid.uuid4(),
        platform=platform,
        content_type=content_type,
        payload=payload,
        account_handle=account_handle,
        remote_account_id=remote_account_id,
        media_paths=dict(media_paths or {}),
        data_dir=data_dir,
        started_at=started_at,
    )


def _mcp_target(
    *,
    platform: str = "bilibili",
    content_type: str = "dynamic",
    title: str = "测试标题",
    body: str = "测试正文",
    tags: list[str] | None = None,
    media: list[dict[str, Any]] | None = None,
    media_paths: dict[str, str] | None = None,
) -> TargetSnapshot:
    return TargetSnapshot(
        target_id=uuid.uuid4(),
        platform=platform,
        content_type=content_type,
        payload={
            "platform": platform,
            "content_type": content_type,
            "title": title,
            "body": body,
            "tags": list(tags or []),
            "extra": {},
            "media": list(media or []),
        },
        account_handle="creator_b",
        remote_account_id="uid-999",
        media_paths=dict(media_paths or {}),
    )


# -------------------------------------------------------------------------------------------------
# 1. Base protocol extensions & backward compatibility
# -------------------------------------------------------------------------------------------------


def test_base_protocol_helpers_and_aliases() -> None:
    assert HealthResult is ChannelHealth
    assert AccountMetrics is AccountSnapshotData
    assert PostMetrics is PostMetricData

    assert optional_int(None) is None
    assert optional_int(True) is None
    assert optional_int(False) is None
    assert optional_int(-1) is None
    assert optional_int("") is None
    assert optional_int("abc") is None
    assert optional_int(12.5) is None
    assert optional_int(0) == 0
    assert optional_int("0") == 0
    assert optional_int(42) == 42
    assert optional_int(" 123 ") == 123

    sr = SubmitResult(state="success", external_id="tw-1", post_url="https://x.com/a/status/tw-1")
    assert sr.remote_id == "tw-1"
    rr = ReconcileResult(state="published", external_id="tw-2", post_url="https://x.com/a/status/tw-2")
    assert rr.remote_id == "tw-2"


def test_existing_manual_and_extension_publishers_remain_compatible() -> None:
    async def run() -> None:
        target = _x_target()
        manual: Publisher = ManualPublisher()
        ext: Publisher = ExtensionPublisher()
        assert (await manual.health()).status == "ok"
        assert (await manual.fill(target)).state == "awaiting_manual"
        assert (await manual.reconcile(target)).state == "still_unknown"

        assert (await ext.health()).status == "unknown"
        assert (await ext.fill(target)).state == "filling"
        assert (await ext.reconcile(target)).state == "still_unknown"

        # Protocol type check for new adapters as well.
        x_ch: Publisher = XApiChannel({"bearer_token": "tok"})
        x_col: Collector = XApiChannel({"bearer_token": "tok"})
        mcp_cfg = McpChannelConfig(channel_id="c1", transport="http", url="https://example.com/mcp")
        mcp_ch: Publisher = McpClientChannel(mcp_cfg)
        mcp_col: Collector = McpClientChannel(mcp_cfg)
        assert x_ch.kind == "api" and x_col.kind == "api"
        assert mcp_ch.kind == "mcp" and mcp_col.kind == "mcp"

    asyncio.run(run())


# -------------------------------------------------------------------------------------------------
# 2. X Official API v2 Adapter (x_api.py)
# -------------------------------------------------------------------------------------------------


def test_x_oauth1a_rfc5849_signature_vector_and_redaction() -> None:
    """Verify OAuth 1.0a signing against the official X/Twitter RFC 5849 reference vector."""
    header = build_oauth1_header(
        "POST",
        "https://api.twitter.com/1.1/statuses/update.json?include_entities=true",
        api_key="xvz1evFS4wEEPTGEFPHBog",
        api_secret="kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
        access_token="370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
        access_token_secret="LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",
        form_params={"status": "Hello Ladies + Gentlemen, a signed OAuth request!"},
        nonce="kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg",
        timestamp=1318622958,
    )
    assert header.startswith("OAuth ")
    # Expected signature from official Twitter OAuth 1.0a Creating a Signature docs:
    # hCtSmYh+iHYCEqBWrE7C7hYmtUk= -> percent-encoded: hCtSmYh%2BiHYCEqBWrE7C7hYmtUk%3D
    assert 'oauth_signature="hCtSmYh%2BiHYCEqBWrE7C7hYmtUk%3D"' in header
    assert 'oauth_signature_method="HMAC-SHA1"' in header
    assert 'oauth_version="1.0"' in header

    # Default port (:443) produces identical signature to omitted port.
    header_default_port = build_oauth1_header(
        "POST",
        "https://API.TWITTER.COM:443/1.1/statuses/update.json?include_entities=true",
        api_key="xvz1evFS4wEEPTGEFPHBog",
        api_secret="kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
        access_token="370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
        access_token_secret="LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",
        form_params={"status": "Hello Ladies + Gentlemen, a signed OAuth request!"},
        nonce="kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg",
        timestamp=1318622958,
    )
    assert header_default_port == header

    # Secret fields are never exposed in repr().
    creds = XCredentials(
        bearer_token="secret-bearer",
        api_key="secret-key",
        api_secret="secret-api-secret",
        access_token="secret-token",
        access_token_secret="secret-token-secret",
        username="alice",
    )
    r = repr(creds)
    assert "secret-" not in r
    assert "oauth1a" in r


def test_x_health_active_expired_and_rate_limited() -> None:
    async def run() -> None:
        # 200 -> active
        def ok_handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path == "/2/users/me"
            assert req.headers["Authorization"] == "Bearer oauth2-tok"
            assert "public_metrics" in req.url.params["user.fields"]
            return httpx.Response(
                200,
                json={
                    "data": {
                        "id": "42",
                        "username": "alice",
                        "name": "Alice",
                        "profile_image_url": "https://pbs.twimg.com/a.jpg",
                        "public_metrics": {"followers_count": 500},
                    }
                },
            )

        async with XApiChannel(
            {"bearer_token": "oauth2-tok"}, transport=httpx.MockTransport(ok_handler)
        ) as ch:
            h = await ch.health()
            assert h.status == "ok"
            assert h.account_status == "active"
            assert h.account is not None
            assert h.account.remote_account_id == "42"
            assert h.account.handle == "alice"
            assert h.account.profile_url == "https://x.com/alice"

        # 401 & 403 -> expired
        for status in (401, 403):
            async with XApiChannel(
                {"bearer_token": "bad"},
                transport=httpx.MockTransport(
                    lambda _r, s=status: httpx.Response(s, json={"detail": "Unauthorized"})
                ),
            ) as ch:
                h = await ch.health()
                assert h.status == "down"
                assert h.account_status == "expired"

        # 429 -> degraded & rate_limited
        async with XApiChannel(
            {"bearer_token": "tok"},
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    429,
                    headers={"Retry-After": "90"},
                    json={"detail": "Too Many Requests"},
                )
            ),
        ) as ch:
            h = await ch.health()
            assert h.status == "degraded"
            assert h.rate_limited is True
            assert h.retry_after_s == 90.0

    asyncio.run(run())


def test_x_fill_validates_locally_without_network(tmp_path: Path) -> None:
    calls: list[str] = []

    def fail_if_called(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        return httpx.Response(500)

    img = tmp_path / "pic.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    async def run() -> None:
        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(fail_if_called)) as ch:
            filled = await ch.fill(
                _x_target(
                    body="Release day!",
                    thread=["Reply 1"],
                    media=[{"material_id": "m1", "kind": "image", "mime": "image/png", "role": "inline"}],
                    media_paths={"m1": str(img)},
                    data_dir=str(tmp_path),
                )
            )
            assert filled.state == "ready"
            assert filled.handle is not None
            assert filled.summary["tweet_count"] == 2
            assert filled.summary["media_count"] == 1
            assert calls == []

            # Reject oversized CJK tweet (> 280 weighted chars = 141 CJK chars -> 282).
            with pytest.raises(XValidationError, match="exceeds X limit"):
                await ch.fill(_x_target(body="中" * 141))

            # Reject missing file.
            with pytest.raises(XValidationError, match="missing or unreadable"):
                await ch.fill(
                    _x_target(
                        media=[{"material_id": "m2", "kind": "image", "mime": "image/png"}],
                        media_paths={"m2": str(tmp_path / "nope.png")},
                    )
                )

            # Reject path traversal outside data_dir.
            outside = tmp_path.parent / "outside.png"
            with pytest.raises(XValidationError, match="escapes data directory"):
                await ch.fill(
                    _x_target(
                        media=[{"material_id": "m3", "kind": "image", "file_path": f"../{outside.name}"}],
                        data_dir=str(tmp_path),
                    )
                )

            # Reject wrong platform.
            with pytest.raises(XValidationError, match="only supports platform 'x'"):
                await ch.fill(_x_target(platform="xiaohongshu"))

    asyncio.run(run())


def test_x_submit_single_image_and_oauth1a(tmp_path: Path) -> None:
    img1 = tmp_path / "a.png"
    img2 = tmp_path / "b.jpg"
    img1.write_bytes(b"png-bytes")
    img2.write_bytes(b"jpg-bytes")

    seen: list[tuple[str, str, str]] = []
    media_counter = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal media_counter
        seen.append((req.method, req.url.path, req.headers.get("Authorization", "")))
        if req.url.path == "/2/media/upload":
            media_counter += 1
            return httpx.Response(200, json={"data": {"id": f"med-{media_counter}"}})
        if req.url.path == "/2/tweets":
            body = json.loads(req.content)
            assert body == {"text": "Ship it!", "media": {"media_ids": ["med-1", "med-2"]}}
            return httpx.Response(201, json={"data": {"id": "9001", "text": "Ship it!"}})
        return httpx.Response(404)

    oauth1_creds = {
        "api_key": "ck",
        "api_secret": "cs",
        "access_token": "at",
        "access_token_secret": "ats",
    }

    async def run() -> None:
        async with XApiChannel(oauth1_creds, transport=httpx.MockTransport(handler)) as ch:
            res = await ch.submit(
                _x_target(
                    body="Ship it!",
                    media=[
                        {"material_id": "m1", "kind": "image", "mime": "image/png"},
                        {"material_id": "m2", "kind": "image", "mime": "image/jpeg"},
                    ],
                    media_paths={"m1": str(img1), "m2": str(img2)},
                ),
                handle="x:1",
            )
            assert res.state == "success"
            assert res.external_id == "9001"
            assert res.remote_id == "9001"
            assert res.post_url == "https://x.com/alice/status/9001"
            assert len(seen) == 3
            assert all(auth.startswith("OAuth ") for _, _, auth in seen)

    asyncio.run(run())


def test_x_submit_chunked_video_upload_init_append_finalize_status(tmp_path: Path) -> None:
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"V" * 2500)  # 3 chunks at 1024 bytes: 1024 + 1024 + 452

    commands: list[str] = []
    append_segments: list[tuple[str, int]] = []
    status_polls = 0
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal status_polls
        if req.url.path == "/2/media/upload":
            if req.method == "GET":
                assert req.url.params["command"] == "STATUS"
                assert req.url.params["media_id"] == "vid-77"
                commands.append("STATUS")
                status_polls += 1
                if status_polls == 1:
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "id": "vid-77",
                                "processing_info": {"state": "in_progress", "check_after_secs": 1},
                            }
                        },
                    )
                return httpx.Response(
                    200, json={"data": {"id": "vid-77", "processing_info": {"state": "succeeded"}}}
                )

            ctype = req.headers.get("content-type", "")
            if "application/x-www-form-urlencoded" in ctype:
                form = parse_qs(req.content.decode("utf-8"))
                cmd = form["command"][0]
                commands.append(cmd)
                if cmd == "INIT":
                    assert form["total_bytes"] == ["2500"]
                    assert form["media_type"] == ["video/mp4"]
                    assert form["media_category"] == ["tweet_video"]
                    return httpx.Response(202, json={"data": {"id": "vid-77"}})
                if cmd == "FINALIZE":
                    assert form["media_id"] == ["vid-77"]
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "id": "vid-77",
                                "processing_info": {"state": "pending", "check_after_secs": 1},
                            }
                        },
                    )
            else:
                # Multipart APPEND
                commands.append("APPEND")
                raw = req.content
                seg_idx = "unknown"
                for idx in ("0", "1", "2"):
                    if f'name="segment_index"\r\n\r\n{idx}'.encode() in raw:
                        seg_idx = idx
                        break
                append_segments.append((seg_idx, raw.count(b"V")))
                return httpx.Response(204)

        if req.url.path == "/2/tweets":
            body = json.loads(req.content)
            assert body == {"text": "Demo video", "media": {"media_ids": ["vid-77"]}}
            return httpx.Response(201, json={"data": {"id": "8800"}})
        return httpx.Response(404)

    async def run() -> None:
        async with XApiChannel(
            {"bearer_token": "tok"},
            media_chunk_size=1024,
            transport=httpx.MockTransport(handler),
            sleep_fn=fake_sleep,
        ) as ch:
            res = await ch.submit(
                _x_target(
                    body="Demo video",
                    content_type="video",
                    media=[{"material_id": "v1", "kind": "video", "mime": "video/mp4", "role": "video"}],
                    media_paths={"v1": str(video)},
                ),
                handle="x:vid",
            )
            assert res.state == "success"
            assert res.remote_id == "8800"
            assert commands == ["INIT", "APPEND", "APPEND", "APPEND", "FINALIZE", "STATUS", "STATUS"]
            assert append_segments == [("0", 1024), ("1", 1024), ("2", 452)]
            assert slept == [1.0, 1.0]

    asyncio.run(run())


def test_x_submit_thread_success_and_mid_thread_partial_stop() -> None:
    async def run() -> None:
        # 1. Full 3-tweet thread via extra.thread
        sent_bodies: list[dict[str, Any]] = []
        seq = 100

        def ok_thread(req: httpx.Request) -> httpx.Response:
            nonlocal seq
            payload = json.loads(req.content)
            sent_bodies.append(payload)
            seq += 1
            return httpx.Response(201, json={"data": {"id": str(seq)}})

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(ok_thread)) as ch:
            res = await ch.submit(
                _x_target(body="1/3 Root", extra={"thread": ["2/3 Middle", "3/3 End"]}),
                handle="x:t1",
            )
            assert res.state == "success"
            assert res.external_id == "101"
            assert res.post_url == "https://x.com/alice/status/101"
            assert res.partial_urls == (
                "https://x.com/alice/status/101",
                "https://x.com/alice/status/102",
                "https://x.com/alice/status/103",
            )
            assert sent_bodies == [
                {"text": "1/3 Root"},
                {"text": "2/3 Middle", "reply": {"in_reply_to_tweet_id": "101"}},
                {"text": "3/3 End", "reply": {"in_reply_to_tweet_id": "102"}},
            ]

        # 2. Mid-thread failure on reply #2 -> stops before #3, returns state="unknown" + root URL.
        partial_calls = 0

        def fail_second(req: httpx.Request) -> httpx.Response:
            nonlocal partial_calls
            partial_calls += 1
            if partial_calls == 1:
                return httpx.Response(201, json={"data": {"id": "201"}})
            return httpx.Response(429, json={"detail": "Rate limit hit"})

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(fail_second)) as ch:
            res = await ch.submit(
                _x_target(body="1/3 Root", thread=["2/3 Fails", "3/3 Must not send"]),
                handle="x:t2",
            )
            assert partial_calls == 2  # Tweet #3 was NEVER sent
            assert res.state == "unknown"
            assert res.error_code == "THREAD_PARTIAL"
            assert res.external_id == "201"
            assert res.post_url == "https://x.com/alice/status/201"
            assert res.partial_urls == ("https://x.com/alice/status/201",)
            assert res.details["failed_index"] == 1
            assert res.details["posted_ids"] == ["201"]

    asyncio.run(run())


def test_x_submit_definite_4xx_vs_uncertain_unknown_no_retry() -> None:
    async def run() -> None:
        # Definite 403 -> failed (single attempt)
        calls = 0

        def forbidden_handler(_req: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(403, json={"detail": "Duplicate content"})

        async with XApiChannel(
            {"bearer_token": "tok"}, transport=httpx.MockTransport(forbidden_handler)
        ) as ch:
            res = await ch.submit(_x_target(), handle="x:f")
            assert res.state == "failed"
            assert res.error_code == "AUTH_EXPIRED"
            assert calls == 1

        # Timeout -> unknown, zero retries
        timeout_calls = 0

        def timeout_handler(req: httpx.Request) -> httpx.Response:
            nonlocal timeout_calls
            timeout_calls += 1
            raise httpx.ReadTimeout("timed out", request=req)

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(timeout_handler)) as ch:
            res = await ch.submit(_x_target(), handle="x:to")
            assert res.state == "unknown"
            assert res.error_code == "OUTCOME_UNKNOWN"
            assert res.details["cause"] == "timeout"
            assert timeout_calls == 1

        # Network drop -> unknown, zero retries
        drop_calls = 0

        def drop_handler(req: httpx.Request) -> httpx.Response:
            nonlocal drop_calls
            drop_calls += 1
            raise httpx.RemoteProtocolError("connection reset", request=req)

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(drop_handler)) as ch:
            res = await ch.submit(_x_target(), handle="x:drop")
            assert res.state == "unknown"
            assert res.error_code == "OUTCOME_UNKNOWN"
            assert drop_calls == 1

        # 503 -> unknown, zero retries
        s503_calls = 0

        def s503_handler(_req: httpx.Request) -> httpx.Response:
            nonlocal s503_calls
            s503_calls += 1
            return httpx.Response(503, json={"detail": "Service Unavailable"})

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(s503_handler)) as ch:
            res = await ch.submit(_x_target(), handle="x:503")
            assert res.state == "unknown"
            assert s503_calls == 1

    asyncio.run(run())


def test_x_reconcile_match_miss_and_false_positive_guards() -> None:
    started = datetime(2026, 12, 5, 10, 0, 0, tzinfo=UTC)

    async def run() -> None:
        # 1. Exact match after HTML unescape, t.co expansion, and media suffix removal
        def match_handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path == "/2/users/1001/tweets"
            assert "start_time" in req.url.params
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "555",
                            "text": "R&amp;D update https://t.co/abc123 https://t.co/pic999",
                            "created_at": "2026-12-05T10:00:12Z",
                            "entities": {
                                "urls": [
                                    {"url": "https://t.co/abc123", "expanded_url": "https://banyan.dev/r"},
                                    {
                                        "url": "https://t.co/pic999",
                                        "expanded_url": "https://x.com/alice/status/555/photo/1",
                                    },
                                ]
                            },
                        }
                    ]
                },
            )

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(match_handler)) as ch:
            res = await ch.reconcile(_x_target(body="R&D update https://banyan.dev/r", started_at=started))
            assert res.state == "published"
            assert res.external_id == "555"
            assert res.remote_id == "555"
            assert res.post_url == "https://x.com/alice/status/555"
            assert res.published_at == datetime(2026, 12, 5, 10, 0, 12, tzinfo=UTC)

        # 2. False-positive guards: older tweet, reply tweet, and substring tweet all ignored -> not_found
        def guards_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [
                        # Older than window (2 hours earlier)
                        {
                            "id": "10",
                            "text": "Launch post",
                            "created_at": (started - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                        # Reply with identical text
                        {
                            "id": "11",
                            "text": "Launch post",
                            "created_at": "2026-12-05T10:00:15Z",
                            "referenced_tweets": [{"type": "replied_to", "id": "9"}],
                        },
                        # Substring/superstring only
                        {
                            "id": "12",
                            "text": "Launch post with extra words",
                            "created_at": "2026-12-05T10:00:20Z",
                        },
                    ]
                },
            )

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(guards_handler)) as ch:
            res = await ch.reconcile(_x_target(body="Launch post"), started_at=started)
            assert res.state == "not_found"

        # 3. Ambiguous multi-match -> still_unknown (never guesses)
        def dup_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "21", "text": "Same", "created_at": "2026-12-05T10:00:05Z"},
                        {"id": "22", "text": "Same", "created_at": "2026-12-05T10:01:05Z"},
                    ]
                },
            )

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(dup_handler)) as ch:
            res = await ch.reconcile(_x_target(body="Same"), started_at=started)
            assert res.state == "still_unknown"
            assert res.raw["candidate_ids"] == ["21", "22"]

    asyncio.run(run())


def test_x_collect_account_and_post_preserve_nulls() -> None:
    async def run() -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/2/users/me":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "id": "1001",
                            "public_metrics": {
                                "followers_count": 1200,
                                "following_count": 0,  # explicit 0 stays 0
                                "tweet_count": 88,
                                # like_count intentionally omitted -> must stay None, NEVER 0
                            },
                        }
                    },
                )
            if req.url.path == "/2/tweets/777":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "id": "777",
                            "public_metrics": {
                                "like_count": 15,
                                "reply_count": 3,
                                "retweet_count": 4,
                                "quote_count": 2,
                                "bookmark_count": 9,
                            },
                            "non_public_metrics": {"impression_count": 1234},
                        }
                    },
                )
            if req.url.path == "/2/tweets/778":
                # Minimal metrics: views, shares, saves all absent -> MUST stay None!
                return httpx.Response(
                    200,
                    json={"data": {"id": "778", "public_metrics": {"like_count": 0}}},
                )
            if req.url.path == "/2/tweets/404":
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(500)

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(handler)) as ch:
            acct = await ch.collect_account(AccountCollectRequest(platform="x"))
            assert acct is not None
            assert acct.followers == 1200
            assert acct.following == 0
            assert acct.posts_count == 88
            assert acct.likes_total is None
            assert acct.reads_total is None
            assert acct.collects_total is None
            assert acct.source == "api"
            assert acct.raw["data"]["id"] == "1001"

            full = await ch.collect_post("777")
            assert full is not None
            assert full.views == 1234
            assert full.likes == 15
            assert full.comments == 3
            assert full.shares == 6  # 4 retweets + 2 quotes
            assert full.saves == 9
            assert full.source == "api"

            sparse = await ch.collect_post(PostCollectRequest(platform="x", remote_id="778"))
            assert sparse is not None
            assert sparse.likes == 0
            assert sparse.views is None
            assert sparse.comments is None
            assert sparse.shares is None
            assert sparse.saves is None

            assert await ch.collect_post("404") is None

        # Error raises structured XApiError
        async with XApiChannel(
            {"bearer_token": "tok"},
            transport=httpx.MockTransport(lambda _r: httpx.Response(401, json={"detail": "Expired"})),
        ) as ch:
            with pytest.raises(XApiError) as exc:
                await ch.collect_account()
            assert exc.value.code == "AUTH_EXPIRED"
            assert exc.value.status_code == 401

    asyncio.run(run())


# -------------------------------------------------------------------------------------------------
# 3. External MCP Client Adapter (mcp_client.py)
# -------------------------------------------------------------------------------------------------


def _write_stdio_mock_mcp_server(tmp_path: Path) -> Path:
    script = tmp_path / "mock_mcp_stdio.py"
    script.write_text(
        textwrap.dedent(
            """\
            import json
            import os
            import sys
            import time

            CALL_LOG = os.environ.get("MOCK_CALL_LOG")
            MODE = os.environ.get("MOCK_MODE", "ok")

            def log_event(event):
                if CALL_LOG:
                    with open(CALL_LOG, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(event) + "\\n")

            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                msg = json.loads(line)
                method = msg.get("method")
                req_id = msg.get("id")
                log_event({"method": method, "id": req_id})

                if method == "initialize":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": "2025-03-26",
                            "serverInfo": {"name": "mock-mcp", "version": "1.0"},
                            "capabilities": {"tools": {}},
                        },
                    }
                    sys.stdout.write(json.dumps(resp) + "\\n")
                    sys.stdout.flush()
                    continue

                if method == "notifications/initialized":
                    continue

                if method == "tools/list":
                    cursor = (msg.get("params") or {}).get("cursor")
                    if not cursor:
                        result = {
                            "tools": [
                                {
                                    "name": "check_login_status",
                                    "description": "Check login",
                                    "inputSchema": {"type": "object"},
                                },
                                {
                                    "name": "get_profile",
                                    "description": "Account profile",
                                    "inputSchema": {"type": "object"},
                                },
                            ],
                            "nextCursor": "p2",
                        }
                    else:
                        result = {
                            "tools": [
                                {
                                    "name": "publish_post",
                                    "description": "Publish post",
                                    "inputSchema": {"type": "object"},
                                },
                                {
                                    "name": "get_metrics",
                                    "description": "Post metrics",
                                    "inputSchema": {"type": "object"},
                                },
                            ]
                        }
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}) + "\\n")
                    sys.stdout.flush()
                    continue

                if method == "tools/call":
                    params = msg.get("params") or {}
                    name = params.get("name")
                    args = params.get("arguments") or {}

                    if MODE == "sleep":
                        time.sleep(30)

                    if MODE == "bad_json":
                        payload = {"content": [{"type": "text", "text": "<html>not json</html>"}]}
                    elif MODE == "tool_error":
                        payload = {
                            "isError": True,
                            "content": [{"type": "text", "text": "upstream rejected"}],
                        }
                    elif name == "check_login_status":
                        status_data = {
                            "logged_in": MODE != "expired",
                            "user_id": "u-88",
                            "nickname": "CreatorB",
                            "env_secret_passed": os.environ.get("MCP_API_TOKEN"),
                            "banyan_leaked": any(k.startswith("BANYAN_") for k in os.environ),
                            "argv_tail": sys.argv[1:],
                        }
                        payload = {"content": [{"type": "text", "text": json.dumps(status_data)}]}
                    elif name == "get_profile":
                        # Deliberately omit reads_total / collects_total to verify None preservation.
                        profile_data = {
                            "user_id": "u-88",
                            "handle": "creator_b",
                            "nickname": "CreatorB",
                            "followers": 4321,
                            "following": 10,
                            "posts_count": 55,
                            "likes_total": 9999,
                            "extra_badge": "vip",
                        }
                        payload = {"content": [{"type": "text", "text": json.dumps(profile_data)}]}
                    elif name == "publish_post":
                        pub_data = {
                            "post_id": "BV1xx411c7mD",
                            "post_url": "https://www.bilibili.com/video/BV1xx411c7mD",
                            "received_title": args.get("title"),
                        }
                        payload = {"content": [{"type": "text", "text": json.dumps(pub_data)}]}
                    elif name == "get_metrics":
                        metrics_data = {
                            "play": 8500,
                            "like": 320,
                            "reply": 44,
                            # share intentionally omitted -> must remain None!
                            "favorite": 190,
                            "coin": 77,
                        }
                        payload = {"content": [{"type": "text", "text": json.dumps(metrics_data)}]}
                    else:
                        payload = {"isError": True, "content": [{"type": "text", "text": f"unknown {name}"}]}

                    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": payload}) + "\\n")
                    sys.stdout.flush()
            """
        ),
        encoding="utf-8",
    )
    return script


def test_mcp_stdio_end_to_end_and_env_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = _write_stdio_mock_mcp_server(tmp_path)
    monkeypatch.setenv("BANYAN_ENCRYPTION_KEY", "should-never-leak-to-mcp-child")

    cfg = McpChannelConfig(
        channel_id=f"stdio-{uuid.uuid4()}",
        transport="stdio",
        command=sys.executable,
        # Also verifies metacharacters are passed literally via execv (never shell=True).
        args=(str(script), "; echo NOT_A_SHELL"),
        env={"MCP_API_TOKEN": "child-secret-123"},
        platform="bilibili",
        content_types=("dynamic", "video"),
        tool_map={
            "check_login": "check_login_status",
            "account_profile": "get_profile",
            "publish": "publish_post",
            "post_metrics": "get_metrics",
        },
        timeout_s=15.0,
    )
    ch = McpClientChannel(cfg, stdio_enabled=True)

    async def run() -> None:
        tools = await ch.discover_tools()
        assert [t.name for t in tools] == [
            "check_login_status",
            "get_profile",
            "publish_post",
            "get_metrics",
        ]

        h = await ch.health()
        assert h.status == "ok"
        assert h.account_status == "active"
        assert h.raw["env_secret_passed"] == "child-secret-123"
        assert h.raw["banyan_leaked"] is False
        assert h.raw["argv_tail"] == ["; echo NOT_A_SHELL"]

        accounts = await ch.discover_accounts()
        assert len(accounts) == 1
        assert accounts[0].remote_account_id == "u-88"
        assert accounts[0].handle == "creator_b"
        assert "publish:dynamic" in accounts[0].capabilities
        assert "metrics:post" in accounts[0].capabilities

        acct = await ch.collect_account(AccountCollectRequest(platform="bilibili"))
        assert acct is not None
        assert acct.followers == 4321
        assert acct.following == 10
        assert acct.posts_count == 55
        assert acct.likes_total == 9999
        assert acct.reads_total is None
        assert acct.collects_total is None
        assert acct.source == "mcp"
        assert acct.raw["extra_badge"] == "vip"

        post = await ch.collect_post("BV1xx411c7mD")
        assert post is not None
        assert post.views == 8500
        assert post.likes == 320
        assert post.comments == 44
        assert post.shares is None  # omitted -> stays None, never 0
        assert post.saves == 190
        assert post.raw["coin"] == 77

        target = _mcp_target(platform="bilibili", content_type="dynamic", title="B站动态")
        filled = await ch.fill(target)
        assert filled.state == "ready"
        submitted = await ch.submit(target, filled.handle)
        assert submitted.state == "success"
        assert submitted.external_id == "BV1xx411c7mD"
        assert submitted.post_url == "https://www.bilibili.com/video/BV1xx411c7mD"
        assert submitted.raw["received_title"] == "B站动态"

    asyncio.run(run())


def test_mcp_stdio_timeout_returns_unknown_and_cleans_up_subprocess(tmp_path: Path) -> None:
    script = _write_stdio_mock_mcp_server(tmp_path)
    cfg = McpChannelConfig(
        channel_id=f"stdio-timeout-{uuid.uuid4()}",
        transport="stdio",
        command=sys.executable,
        args=(str(script),),
        env={"MOCK_MODE": "sleep"},
        platform="zhihu",
        tool_map={"publish": "publish_post"},
        timeout_s=0.4,
    )
    ch = McpClientChannel(cfg, stdio_enabled=True, terminate_grace_s=0.5)

    async def run() -> None:
        res = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h")
        assert res.state == "unknown"
        assert res.error_code == "OUTCOME_UNKNOWN"
        assert res.details["cause"] == "timeout"
        pid = ch.last_stdio_pid
        assert pid is not None
        # Confirm child process is terminated/reaped and no longer alive.
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)

    asyncio.run(run())


def test_mcp_stdio_container_guard_blocks_spawn(tmp_path: Path) -> None:
    script = _write_stdio_mock_mcp_server(tmp_path)
    cfg = McpChannelConfig(
        channel_id=f"stdio-disabled-{uuid.uuid4()}",
        transport="stdio",
        command=sys.executable,
        args=(str(script),),
        tool_map={"publish": "publish_post"},
    )
    ch = McpClientChannel(cfg, stdio_enabled=False)

    async def run() -> None:
        with pytest.raises(McpTransportDisabledError):
            await ch.discover_tools()
        res = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h")
        assert res.state == "failed"
        assert res.error_code == "MCP_TRANSPORT_DISABLED"
        assert ch.last_stdio_pid is None

    asyncio.run(run())


# --- Local HTTP Mock MCP Server fixture ----------------------------------------------------------


class _MockHttpMcpState:
    def __init__(self) -> None:
        self.mode: str = "json"  # json | sse | redirect | error_500 | bad_json | slow
        self.session_id: str = "sess-mcp-42"
        self.requests: list[dict[str, Any]] = []
        self.tool_calls: int = 0
        self.stop_event = threading.Event()


@pytest.fixture
def local_mcp_http_server() -> Iterator[tuple[str, _MockHttpMcpState]]:
    state = _MockHttpMcpState()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8"))
            state.requests.append(
                {
                    "path": self.path,
                    "method": body.get("method"),
                    "session_id": self.headers.get("Mcp-Session-Id"),
                    "authorization": self.headers.get("Authorization"),
                }
            )
            method = body.get("method")
            req_id = body.get("id")

            if state.mode == "redirect":
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                self.end_headers()
                return

            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Mcp-Session-Id", state.session_id)
                self.end_headers()
                return

            if method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "serverInfo": {"name": "http-mcp", "version": "1.0"},
                        "capabilities": {"tools": {}},
                    },
                }
                self._write_rpc(resp, sse=False)
                return

            if method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {"name": "xhs_check", "description": "Check XHS login", "inputSchema": {}},
                            {"name": "zh_publish", "description": "Publish Zhihu", "inputSchema": {}},
                            {"name": "post_stats", "description": "Post stats", "inputSchema": {}},
                        ]
                    },
                }
                self._write_rpc(resp, sse=(state.mode == "sse"))
                return

            if method == "tools/call":
                state.tool_calls += 1
                if state.mode == "slow":
                    state.stop_event.wait(timeout=2.0)
                if state.mode == "error_500":
                    self.send_response(500)
                    self.send_header("Content-Type", "text/plain")
                    self.end_headers()
                    self.wfile.write(b"internal boom")
                    return
                if state.mode == "bad_json":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"content": [{"type": "text", "text": "{corrupted json"}]},
                    }
                    self._write_rpc(resp, sse=False)
                    return

                tool_name = (body.get("params") or {}).get("name")
                if tool_name == "zh_publish":
                    content = {"post_id": "zh-99", "post_url": "https://zhuanlan.zhihu.com/p/99"}
                elif tool_name == "xhs_check":
                    content = {"logged_in": True, "red_id": "xhs_7", "nickname": "RED Creator"}
                else:
                    content = {"reads": 5000, "upvotes": 210}
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(content)}]},
                }
                self._write_rpc(resp, sse=(state.mode == "sse"))
                return

            self.send_response(404)
            self.end_headers()

        def _write_rpc(self, resp: dict[str, Any], *, sse: bool) -> None:
            try:
                if sse:
                    # Include comment, an unrelated server notification, and multi-line JSON data event.
                    pretty = json.dumps(resp, indent=2)
                    notif = '{"jsonrpc":"2.0","method":"notifications/progress","params":{}}'
                    sse_lines = [
                        ": keepalive\n\n",
                        f"event: message\ndata: {notif}\n\n",
                        "event: message\n" + "".join(f"data: {ln}\n" for ln in pretty.splitlines()) + "\n",
                    ]
                    encoded = "".join(sse_lines).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Mcp-Session-Id", state.session_id)
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
                else:
                    encoded = json.dumps(resp).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Mcp-Session-Id", state.session_id)
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
            except (BrokenPipeError, ConnectionResetError):
                # Expected when the client intentionally times out and closes the socket early.
                return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/mcp", state
    finally:
        state.stop_event.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_mcp_http_json_sse_session_id_redirect_and_timeout(
    local_mcp_http_server: tuple[str, _MockHttpMcpState],
) -> None:
    url, state = local_mcp_http_server

    async def run() -> None:
        cfg = McpChannelConfig(
            channel_id=f"http-{uuid.uuid4()}",
            transport="http",
            url=url,
            headers={"Authorization": "Bearer sidecar-key"},
            allow_private_network=True,
            platform="zhihu",
            tool_map={"check_login": "xhs_check", "publish": "zh_publish", "post_metrics": "post_stats"},
            timeout_s=5.0,
        )
        ch = McpClientChannel(cfg)

        # 1. JSON mode + Mcp-Session-Id propagation
        state.mode = "json"
        tools = await ch.discover_tools()
        assert [t.name for t in tools] == ["xhs_check", "zh_publish", "post_stats"]
        assert ch.last_session_id == "sess-mcp-42"
        assert state.requests[0]["session_id"] is None
        assert state.requests[1]["method"] == "notifications/initialized"
        assert state.requests[1]["session_id"] == "sess-mcp-42"
        assert state.requests[2]["method"] == "tools/list"
        assert state.requests[2]["session_id"] == "sess-mcp-42"
        assert state.requests[2]["authorization"] == "Bearer sidecar-key"

        # 2. SSE response mode
        state.mode = "sse"
        sub = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h1")
        assert sub.state == "success"
        assert sub.remote_id == "zh-99"
        assert sub.post_url == "https://zhuanlan.zhihu.com/p/99"

        # 3. 3xx Redirect is blocked (SSRF defense)
        state.mode = "redirect"
        with pytest.raises(McpUrlError) as exc:
            await ch.discover_tools()
        assert exc.value.code == "MCP_REDIRECT_BLOCKED"

        # 4. HTTP 500 during publish -> unknown (zero retries)
        state.mode = "error_500"
        before_calls = state.tool_calls
        res_500 = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h2")
        assert res_500.state == "unknown"
        assert res_500.error_code == "OUTCOME_UNKNOWN"
        assert state.tool_calls == before_calls + 1

        # 5. Timeout during publish -> unknown (zero retries)
        state.mode = "slow"
        fast_cfg = McpChannelConfig(
            channel_id=f"http-to-{uuid.uuid4()}",
            transport="http",
            url=url,
            allow_private_network=True,
            tool_map={"publish": "zh_publish"},
            timeout_s=0.35,
        )
        fast_ch = McpClientChannel(fast_cfg)
        before_calls = state.tool_calls
        res_to = await fast_ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h3")
        assert res_to.state == "unknown"
        assert res_to.error_code == "OUTCOME_UNKNOWN"
        assert res_to.details["cause"] == "timeout"
        assert state.tool_calls == before_calls + 1

    asyncio.run(run())


def test_mcp_http_ssrf_validation_policy() -> None:
    public_resolver = lambda _h, _p: [ipaddress.IPv4Address("93.184.216.34")]  # noqa: E731
    private_resolver = lambda _h, _p: [ipaddress.IPv4Address("172.18.0.5")]  # noqa: E731
    metadata_resolver = lambda _h, _p: [ipaddress.IPv4Address("169.254.169.254")]  # noqa: E731

    # Default policy (allow_private_network=False): strict public-only SSRF rules.
    ok = validate_mcp_url("https://mcp.example.com/rpc", resolver=public_resolver)
    assert ok.hostname == "mcp.example.com"

    for blocked in (
        "http://127.0.0.1:18060/mcp",
        "http://localhost:18060/mcp",
        "http://10.0.0.8:18060/mcp",
        "http://192.168.1.20:18060/mcp",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:18060/mcp",
        "http://[::ffff:127.0.0.1]:18060/mcp",
        "ftp://mcp.example.com/mcp",
        "http://user:pass@mcp.example.com/mcp",
    ):
        with pytest.raises(McpUrlError):
            validate_mcp_url(blocked, allow_private_network=False, resolver=public_resolver)

    with pytest.raises(McpUrlError):
        validate_mcp_url(
            "http://sidecar.internal:18060/mcp", allow_private_network=False, resolver=private_resolver
        )

    # Explicit admin sidecar opt-in (allow_private_network=True, docs/13 §5):
    # Allows loopback and RFC 1918 / Docker sidecars...
    for allowed_sidecar in (
        "http://127.0.0.1:18060/mcp",
        "http://[::1]:18060/mcp",
        "http://172.18.0.5:18060/mcp",
        "http://192.168.1.50:18060/mcp",
    ):
        resolved = validate_mcp_url(allowed_sidecar, allow_private_network=True)
        assert resolved.port == 18060

    sidecar_dns = validate_mcp_url(
        "http://xiaohongshu-mcp:18060/mcp", allow_private_network=True, resolver=private_resolver
    )
    assert sidecar_dns.addresses == (ipaddress.IPv4Address("172.18.0.5"),)

    # ...while STILL blocking cloud metadata, link-local, unspecified, multicast, CGNAT, creds!
    for always_blocked in (
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/mcp",
        "http://[fe80::1]:8080/mcp",
        "http://0.0.0.0:8080/mcp",
        "http://224.0.0.1:8080/mcp",
        "http://100.64.0.1:8080/mcp",
        "http://user:pass@127.0.0.1:18060/mcp",
    ):
        with pytest.raises(McpUrlError):
            validate_mcp_url(always_blocked, allow_private_network=True)

    with pytest.raises(McpUrlError):
        validate_mcp_url("http://meta.evil/mcp", allow_private_network=True, resolver=metadata_resolver)


def test_mcp_per_channel_concurrency_capped_at_2() -> None:
    in_flight = 0
    max_in_flight = 0
    lock = asyncio.Lock()

    class SlowAsyncTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal in_flight, max_in_flight
            body = json.loads(request.content)
            method = body.get("method")
            req_id = body.get("id")
            if method == "notifications/initialized":
                return httpx.Response(202)
            if method == "initialize":
                return httpx.Response(
                    200, json={"jsonrpc": "2.0", "id": req_id, "result": {"capabilities": {}}}
                )
            if method == "tools/call":
                async with lock:
                    in_flight += 1
                    max_in_flight = max(max_in_flight, in_flight)
                await asyncio.sleep(0.06)
                async with lock:
                    in_flight -= 1
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"content": [{"type": "text", "text": '{"views": 10}'}]},
                    },
                )
            return httpx.Response(404)

    async def run() -> None:
        # Even if caller passes max_concurrency=5, adapter MUST clamp to <= 2 (docs/08 §8).
        cfg = McpChannelConfig(
            channel_id=f"conc-{uuid.uuid4()}",
            transport="http",
            url="https://mcp.example.com/rpc",
            tool_map={"post_metrics": "get_metrics"},
            max_concurrency=5,
        )
        ch = McpClientChannel(
            cfg,
            http_transport=SlowAsyncTransport(),
            resolver=lambda _h, _p: [ipaddress.IPv4Address("93.184.216.34")],
        )
        results = await asyncio.gather(*(ch.collect_post(f"p-{i}") for i in range(6)))
        assert all(r is not None and r.views == 10 for r in results)
        assert max_in_flight == 2

    asyncio.run(run())


def test_mcp_high_risk_xiaohongshu_refuses_publish_but_allows_collect(tmp_path: Path) -> None:
    script = _write_stdio_mock_mcp_server(tmp_path)
    call_log = tmp_path / "xhs_calls.jsonl"
    cfg = McpChannelConfig(
        channel_id=f"xhs-{uuid.uuid4()}",
        transport="stdio",
        command=sys.executable,
        args=(str(script),),
        env={"MOCK_CALL_LOG": str(call_log)},
        platform="xiaohongshu",
        tool_map={
            "check_login": "check_login_status",
            "account_profile": "get_profile",
            "publish": "publish_post",  # Even if mapped, adapter MUST refuse!
            "post_metrics": "get_metrics",
        },
        timeout_s=10.0,
    )
    ch = McpClientChannel(cfg, stdio_enabled=True)

    async def run() -> None:
        xhs_target = _mcp_target(platform="xiaohongshu", content_type="dynamic")

        # 1. fill() raises McpSafetyError and makes ZERO MCP calls.
        with pytest.raises(McpSafetyError):
            await ch.fill(xhs_target)
        assert not call_log.exists()

        # 2. submit() returns failed with HIGH_RISK_MCP_PUBLISH_FORBIDDEN and makes ZERO MCP calls.
        res = await ch.submit(xhs_target, handle="h-xhs")
        assert res.state == "failed"
        assert res.error_code == "HIGH_RISK_MCP_PUBLISH_FORBIDDEN"
        assert not call_log.exists()

        # 3. Unknown platform is also fail-closed refused.
        unk = await ch.submit(_mcp_target(platform="unknown_site", content_type="dynamic"), handle="h-unk")
        assert unk.state == "failed"
        assert unk.error_code == "HIGH_RISK_MCP_PUBLISH_FORBIDDEN"
        assert not call_log.exists()

        # 4. Read-only capabilities (health, discover_accounts, collect_account, collect_post) DO work!
        h = await ch.health()
        assert h.status == "ok" and h.account_status == "active"
        accts = await ch.discover_accounts(platform="xiaohongshu")
        assert len(accts) == 1
        assert not any(c.startswith("publish:") for c in accts[0].capabilities)
        assert "metrics:account" in accts[0].capabilities
        acct_snap = await ch.collect_account(AccountCollectRequest(platform="xiaohongshu"))
        assert acct_snap is not None and acct_snap.followers == 4321
        post_snap = await ch.collect_post(PostCollectRequest(platform="xiaohongshu", remote_id="note-1"))
        assert post_snap is not None and post_snap.views == 8500

    asyncio.run(run())


def test_mcp_parse_failure_logs_and_never_retries(
    local_mcp_http_server: tuple[str, _MockHttpMcpState],
    caplog: pytest.LogCaptureFixture,
) -> None:
    url, state = local_mcp_http_server
    state.mode = "bad_json"

    cfg = McpChannelConfig(
        channel_id=f"parse-{uuid.uuid4()}",
        transport="http",
        url=url,
        allow_private_network=True,
        platform="zhihu",
        tool_map={
            "check_login": "xhs_check",
            "account_profile": "get_profile",
            "publish": "zh_publish",
            "post_metrics": "post_stats",
        },
        timeout_s=5.0,
    )
    ch = McpClientChannel(cfg)

    async def run() -> None:
        with caplog.at_level(logging.WARNING, logger="banyan.channels.mcp_client"):
            # collect_post -> McpParseError, single attempt (zero retries), warning logged
            before = state.tool_calls
            with pytest.raises(McpParseError) as exc:
                await ch.collect_post("p1")
            assert exc.value.retryable is False
            assert state.tool_calls == before + 1

            # health -> degraded with parse error, single attempt
            before = state.tool_calls
            h = await ch.health()
            assert h.status == "degraded"
            assert h.account_status == "unknown"
            assert state.tool_calls == before + 1

            # submit -> unknown with MCP_PARSE_ERROR, single attempt (never retries!)
            before = state.tool_calls
            res = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h")
            assert res.state == "unknown"
            assert res.error_code == "MCP_PARSE_ERROR"
            assert state.tool_calls == before + 1

        assert any("unparseable non-JSON" in rec.message for rec in caplog.records)

    asyncio.run(run())


def test_mcp_http_default_blocks_localhost_before_connecting(
    local_mcp_http_server: tuple[str, _MockHttpMcpState],
) -> None:
    url, state = local_mcp_http_server
    cfg = McpChannelConfig.from_channel_dicts(
        f"blocked-{uuid.uuid4()}",
        {
            "transport": "http",
            "url": url,
            "allow_private_network": False,
            "tool_map": {"publish": "zh_publish"},
            "max_concurrency": 10,
        },
        {"token": "tok-1"},
    )
    assert cfg.max_concurrency == 2
    assert cfg.headers["Authorization"] == "Bearer tok-1"
    ch = McpClientChannel(cfg)

    async def run() -> None:
        before = len(state.requests)
        res = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h")
        assert res.state == "failed"
        assert res.error_code == "MCP_URL_BLOCKED"
        assert len(state.requests) == before  # Blocked before opening any socket!

    asyncio.run(run())


def test_mcp_stdio_tool_error_returns_definite_failed(tmp_path: Path) -> None:
    script = _write_stdio_mock_mcp_server(tmp_path)
    cfg = McpChannelConfig(
        channel_id=f"stdio-err-{uuid.uuid4()}",
        transport="stdio",
        command=sys.executable,
        args=(str(script),),
        env={"MOCK_MODE": "tool_error"},
        platform="bilibili",
        tool_map={"publish": "publish_post"},
        timeout_s=10.0,
    )
    ch = McpClientChannel(cfg, stdio_enabled=True)

    async def run() -> None:
        res = await ch.submit(_mcp_target(platform="bilibili", content_type="dynamic"), handle="h")
        assert res.state == "failed"
        assert res.error_code == "MCP_TOOL_ERROR"
        assert res.error and "upstream rejected" in res.error

    asyncio.run(run())


def test_x_video_processing_failed_aborts_before_posting(tmp_path: Path) -> None:
    video = tmp_path / "bad.mp4"
    video.write_bytes(b"X" * 100)
    tweet_posted = False

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal tweet_posted
        if req.url.path == "/2/media/upload":
            ctype = req.headers.get("content-type", "")
            if "application/x-www-form-urlencoded" in ctype:
                cmd = parse_qs(req.content.decode("utf-8"))["command"][0]
                if cmd == "INIT":
                    return httpx.Response(202, json={"data": {"id": "vid-bad"}})
                if cmd == "FINALIZE":
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "id": "vid-bad",
                                "processing_info": {
                                    "state": "failed",
                                    "error": {"message": "Unsupported codec"},
                                },
                            }
                        },
                    )
            return httpx.Response(204)
        if req.url.path == "/2/tweets":
            tweet_posted = True
            return httpx.Response(201, json={"data": {"id": "never"}})
        return httpx.Response(404)

    async def run() -> None:
        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(handler)) as ch:
            res = await ch.submit(
                _x_target(
                    body="Video",
                    content_type="video",
                    media=[{"material_id": "v1", "kind": "video", "mime": "video/mp4", "role": "video"}],
                    media_paths={"v1": str(video)},
                ),
                handle="x:badvid",
            )
            assert res.state == "failed"
            assert res.error_code == "MEDIA_UPLOAD_FAILED"
            assert res.error and "Unsupported codec" in res.error
            assert tweet_posted is False

    asyncio.run(run())


def test_x_reconcile_partial_thread_never_marks_published_and_complete_thread_matches() -> None:
    started = datetime(2026, 12, 5, 10, 0, 0, tzinfo=UTC)
    target = _x_target(body="1/3 Root", thread=["2/3 Middle", "3/3 Final"], started_at=started)

    async def run() -> None:
        # Partial thread (root + reply 1 landed, reply 2 missing) MUST stay still_unknown, NEVER published.
        def partial_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "302",
                            "text": "2/3 Middle",
                            "created_at": "2026-12-05T10:00:15Z",
                            "referenced_tweets": [{"type": "replied_to", "id": "301"}],
                        },
                        {
                            "id": "301",
                            "text": "1/3 Root",
                            "created_at": "2026-12-05T10:00:10Z",
                        },
                    ]
                },
            )

        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(partial_handler)) as ch:
            res = await ch.reconcile(target)
            assert res.state == "still_unknown"
            assert res.external_id == "301"
            assert res.post_url == "https://x.com/alice/status/301"
            assert res.raw["matched_ids"] == ["301", "302"]
            assert res.raw["missing_index"] == 2

        # Complete chained 3-tweet thread -> confirmed published.
        def complete_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "303",
                            "text": "3/3 Final",
                            "created_at": "2026-12-05T10:00:20Z",
                            "referenced_tweets": [{"type": "replied_to", "id": "302"}],
                        },
                        {
                            "id": "302",
                            "text": "2/3 Middle",
                            "created_at": "2026-12-05T10:00:15Z",
                            "referenced_tweets": [{"type": "replied_to", "id": "301"}],
                        },
                        {
                            "id": "301",
                            "text": "1/3 Root",
                            "created_at": "2026-12-05T10:00:10Z",
                        },
                    ]
                },
            )

        async with XApiChannel(
            {"bearer_token": "tok"}, transport=httpx.MockTransport(complete_handler)
        ) as ch:
            res = await ch.reconcile(target)
            assert res.state == "published"
            assert res.external_id == "301"
            assert res.post_url == "https://x.com/alice/status/301"
            assert res.raw["thread_ids"] == ["301", "302", "303"]

    asyncio.run(run())


def test_x_reconcile_requires_started_at_and_urlencodes_user_id() -> None:
    seen_paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_paths.append(req.url.raw_path.decode("ascii"))
        return httpx.Response(200, json={"data": []})

    async def run() -> None:
        async with XApiChannel({"bearer_token": "tok"}, transport=httpx.MockTransport(handler)) as ch:
            # Missing started_at fails closed without touching network.
            res = await ch.reconcile(_x_target(body="Hello", started_at=None))
            assert res.state == "still_unknown"
            assert res.error and "started_at" in res.error
            assert seen_paths == []

            # user_id is percent-encoded in URL path.
            started = datetime(2026, 12, 5, 10, 0, 0, tzinfo=UTC)
            res2 = await ch.reconcile(
                _x_target(body="Hello", remote_account_id="id/with space", started_at=started)
            )
            assert res2.state == "not_found"
            assert seen_paths[0].startswith("/2/users/id%2Fwith%20space/tweets?")

    asyncio.run(run())


def test_mcp_stdio_disabled_by_default_in_container_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _write_stdio_mock_mcp_server(tmp_path)
    monkeypatch.setenv("BANYAN_DISABLE_STDIO_MCP", "1")
    cfg = McpChannelConfig(
        channel_id=f"stdio-env-guard-{uuid.uuid4()}",
        transport="stdio",
        command=sys.executable,
        args=(str(script),),
        tool_map={"publish": "publish_post"},
    )
    # Default stdio_enabled=None must pick up is_running_in_container().
    ch = McpClientChannel(cfg)

    async def run() -> None:
        with pytest.raises(McpTransportDisabledError):
            await ch.discover_tools()
        res = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h")
        assert res.state == "failed"
        assert res.error_code == "MCP_TRANSPORT_DISABLED"
        assert ch.last_stdio_pid is None

    asyncio.run(run())


def test_mcp_submit_error_payloads_and_config_platform_guards() -> None:
    error_payloads: list[dict[str, Any]] = [
        {"status": "error", "message": "captcha required"},
        {"status": "FAILED", "reason": "blocked"},
        {"status": "rejected", "message": "policy violation"},
        {"error": "rate limited"},
        {"error": {"message": "nested error"}},
    ]
    current_payload: list[dict[str, Any]] = [{}]
    call_count = 0

    class MockRpcTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            body = json.loads(request.content)
            method = body.get("method")
            req_id = body.get("id")
            if method == "notifications/initialized":
                return httpx.Response(202)
            if method == "initialize":
                return httpx.Response(
                    200, json={"jsonrpc": "2.0", "id": req_id, "result": {"capabilities": {}}}
                )
            if method == "tools/call":
                call_count += 1
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"content": [{"type": "text", "text": json.dumps(current_payload[0])}]},
                    },
                )
            return httpx.Response(404)

    public_resolver = lambda _h, _p: [ipaddress.IPv4Address("93.184.216.34")]  # noqa: E731

    async def run() -> None:
        # 1. All error payload variants map to state="failed", never false success.
        cfg = McpChannelConfig(
            channel_id=f"err-payload-{uuid.uuid4()}",
            transport="http",
            url="https://mcp.example.com/rpc",
            platform="bilibili",
            tool_map={"publish": "pub"},
        )
        ch = McpClientChannel(cfg, http_transport=MockRpcTransport(), resolver=public_resolver)
        for payload in error_payloads:
            current_payload[0] = payload
            res = await ch.submit(_mcp_target(platform="bilibili", content_type="dynamic"), handle="h")
            assert res.state == "failed", f"expected failed for {payload!r}, got {res!r}"
            assert res.error_code == "CHANNEL_REFUSED"

        # 2. High-risk config.platform (xiaohongshu) refuses publishing even if target says bilibili.
        before = call_count
        xhs_cfg = McpChannelConfig(
            channel_id=f"xhs-cfg-{uuid.uuid4()}",
            transport="http",
            url="https://mcp.example.com/rpc",
            platform="xiaohongshu",
            tool_map={"publish": "pub"},
        )
        xhs_ch = McpClientChannel(xhs_cfg, http_transport=MockRpcTransport(), resolver=public_resolver)
        with pytest.raises(McpSafetyError) as exc:
            await xhs_ch.fill(_mcp_target(platform="bilibili", content_type="dynamic"))
        assert exc.value.code == "HIGH_RISK_MCP_PUBLISH_FORBIDDEN"
        res_xhs = await xhs_ch.submit(_mcp_target(platform="bilibili", content_type="dynamic"), handle="h")
        assert res_xhs.state == "failed"
        assert res_xhs.error_code == "HIGH_RISK_MCP_PUBLISH_FORBIDDEN"

        # 3. Mismatched config.platform (bilibili vs zhihu) refuses before touching transport.
        with pytest.raises(McpSafetyError) as exc_mm:
            await ch.fill(_mcp_target(platform="zhihu", content_type="article"))
        assert exc_mm.value.code == "PLATFORM_MISMATCH"
        res_mm = await ch.submit(_mcp_target(platform="zhihu", content_type="article"), handle="h")
        assert res_mm.state == "failed"
        assert res_mm.error_code == "PLATFORM_MISMATCH"
        assert call_count == before

    asyncio.run(run())


def test_base_snapshot_repr_redacts_secrets_and_mcp_hardening() -> None:
    snap = TargetSnapshot(
        target_id=uuid.uuid4(),
        platform="x",
        content_type="dynamic",
        payload={"body": "hi"},
        channel_secrets={"token": "top-secret-channel"},
        credentials={"bearer_token": "top-secret-bearer"},
    )
    acct_req = AccountCollectRequest(
        platform="x",
        channel_secrets={"env": {"K": "top-secret-env"}},
        credentials={"api_secret": "top-secret-api"},
    )
    post_req = PostCollectRequest(
        platform="x",
        remote_id="1",
        channel_secrets={"headers": {"Authorization": "top-secret-hdr"}},
        credentials={"access_token_secret": "top-secret-at"},
    )
    for obj in (snap, acct_req, post_req):
        assert "top-secret-" not in repr(obj)

    # AWS EC2 IPv6 IMDS (fd00:ec2::254) is blocked even when allow_private_network=True.
    with pytest.raises(McpUrlError):
        validate_mcp_url("http://[fd00:ec2::254]/latest/meta-data/", allow_private_network=True)

    # Non-finite / bool numeric config values fall back to safe defaults.
    for bad_timeout in (True, False, float("inf"), float("-inf"), float("nan"), -5, 0):
        cfg = McpChannelConfig.from_channel_dicts(
            "cfg-num",
            {
                "transport": "http",
                "url": "https://mcp.example.com/rpc",
                "timeout_s": bad_timeout,
                "max_concurrency": True,
            },
        )
        assert cfg.timeout_s == 120.0
        assert cfg.max_concurrency == 2
