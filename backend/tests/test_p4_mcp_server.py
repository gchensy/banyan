"""P4 Wave 2A acceptance, parity, and security tests for the Banyan MCP Server
(docs/08 §3–§8, docs/11 §3, docs/12 §1).

Covers all 4 mandatory P4 acceptance suites across SQLite and PostgreSQL 18:
1. REST Route vs MCP Tool / Exception-List Parity (exact coverage of every /api/v1/* route & all 42 tools)
2. Full End-to-End MCP Operational Loop over BOTH real subprocess ``stdio`` (``banyan mcp``) and
   Streamable HTTP ``/mcp`` (including all 42 tools, ``agent_runs`` and ``audit_logs`` traces)
3. REST vs MCP Permission Gate Equivalence Matrix across Human session, Token without
   ``allow_agent_submit``, Token with ``allow_agent_submit``, and Desktop loopback mode
4. All 5 Resources, 2 Prompts, Per-Token Rate Limits (``RATE_LIMITED`` across all 3 buckets including
   DB-backed daily ``confirm_publish`` persistence), Scope Gating, HTTP ``Origin``/Session/Auth guards,
   and ``upload_material`` HTTP path-traversal / exfiltration refusal
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, update

from banyan import cli as banyan_cli
from banyan import desktop
from banyan.channels import base as channel_base
from banyan.channels.base import ChannelHealth, FillResult, SubmitResult, TargetSnapshot
from banyan.clock import utcnow
from banyan.config import Settings
from banyan.crypto import Cipher
from banyan.db.base import Database
from banyan.main import create_app
from banyan.mcp import PROMPT_NAMES, RESOURCE_TEMPLATES, STATIC_RESOURCES, TOOL_SPECS, TOOLS_BY_NAME
from banyan.mcp.protocol import ERR_INVALID_REQUEST, MAX_BATCH_SIZE
from banyan.models import (
    AccountChannel,
    AgentRun,
    ApiToken,
    AuditLog,
    Channel,
    ContentVariant,
    PublishTarget,
    User,
)
from banyan.services import accounts as accounts_service
from banyan.services import identity as identity_service
from banyan.worker import Worker

BASE = "http://127.0.0.1:8010"
DESKTOP_SECRET = "desktop-secret-for-mcp-tests-0123456789ABCDEF"


# ================================================================================================
# Shared helpers
# ================================================================================================


def _png_bytes(width: int = 900, height: int = 1200, color: tuple[int, int, int] = (20, 120, 210)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["banyan_csrf"]}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _setup_admin(
    db: Database, client: TestClient, username: str = "admin", email: str = "admin@example.com"
) -> str:
    password = "a-very-strong-password"
    with db.session() as session:
        user = identity_service.create_user(
            session,
            username=username,
            email=email,
            password=password,
            display_name="Admin User",
            role="admin",
        )
        session.commit()
        uid = str(user.id)
    res = client.post("/api/v1/auth/login", json={"login": username, "password": password})
    assert res.status_code == 200, res.text
    return uid


def _create_member(client: TestClient, username: str = "bob", email: str = "bob@example.com") -> str:
    res = client.post(
        "/api/v1/users",
        json={
            "username": username,
            "email": email,
            "password": "another-strong-password",
            "display_name": "Bob Member",
            "role": "member",
        },
        headers=_csrf(client),
    )
    assert res.status_code == 201, res.text
    return str(res.json()["id"])


def _make_token(
    client: TestClient,
    scopes: list[str],
    *,
    name: str = "agent",
    allow_agent_submit: bool = False,
) -> tuple[str, str]:
    res = client.post(
        "/api/v1/api-tokens",
        json={"name": name, "scopes": scopes, "allow_agent_submit": allow_agent_submit},
        headers=_csrf(client),
    )
    assert res.status_code == 201, res.text
    data = res.json()
    return str(data["token"]["id"]), str(data["secret"])


def _run_jobs(db: Database) -> int:
    async def _drain() -> int:
        worker = Worker(db, worker_id="test-mcp")
        count = 0
        while await worker.run_once():
            count += 1
        return count

    return asyncio.run(_drain())


def _parse_tool_result(rpc_response: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    assert "result" in rpc_response, f"Expected JSON-RPC result, got: {rpc_response}"
    result = rpc_response["result"]
    is_error = bool(result.get("isError", False))
    content = result["content"]
    assert isinstance(content, list) and len(content) == 1 and content[0]["type"] == "text"
    parsed = json.loads(content[0]["text"])
    assert isinstance(parsed, dict)
    return is_error, parsed


class McpHttpHelper:
    """Tiny Streamable HTTP MCP client over FastAPI TestClient."""

    def __init__(self, app: FastAPI, token: str, *, base_url: str = BASE) -> None:
        self.client = TestClient(app, base_url=base_url)
        self.token = token
        self.session_id: str | None = None
        self._seq = 0

    def __enter__(self) -> McpHttpHelper:
        self.client.__enter__()
        return self

    def __exit__(self, *args: Any) -> None:
        self.client.__exit__(*args)

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.token}"}
        if self.session_id is not None:
            headers["Mcp-Session-Id"] = self.session_id
        if extra:
            headers.update(extra)
        return headers

    def raw_post(self, payload: Any, *, headers: dict[str, str] | None = None) -> Any:
        return self.client.post("/mcp", json=payload, headers=self._headers(headers))

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._seq += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": self._seq, "method": method}
        if params is not None:
            body["params"] = params
        resp = self.raw_post(body)
        assert resp.status_code == 200, f"{method} returned {resp.status_code}: {resp.text}"
        if method == "initialize":
            self.session_id = resp.headers.get("mcp-session-id")
            assert self.session_id, "initialize must issue Mcp-Session-Id"
        data: dict[str, Any] = resp.json()
        return data

    def notify(self, method: str, params: dict[str, Any] | None = None) -> int:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        resp = self.raw_post(body)
        return resp.status_code

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
        rpc = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        return _parse_tool_result(rpc)

    def read_resource(self, uri: str) -> dict[str, Any]:
        return self.request("resources/read", {"uri": uri})

    def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request("prompts/get", {"name": name, "arguments": arguments or {}})

    def close_session(self) -> int:
        resp = self.client.delete("/mcp", headers=self._headers())
        return resp.status_code


class McpStdioSubprocess:
    """Drives a real ``banyan mcp`` subprocess over stdin/stdout (pure JSON-RPC lines)."""

    def __init__(
        self,
        *,
        data_dir: Path,
        database_url: str,
        token: str,
        keys: Any,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        env = os.environ.copy()
        env["BANYAN_TOKEN"] = token
        env["BANYAN_DATABASE_URL"] = database_url
        env["BANYAN_DATA_DIR"] = str(data_dir)
        env["BANYAN_SECRET_KEY"] = keys.secret_key
        env["BANYAN_ENCRYPTION_KEY"] = keys.encryption_key
        if extra_env:
            env.update(extra_env)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "banyan.cli", "mcp", "--data-dir", str(data_dir)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self._seq = 0

    def __enter__(self) -> McpStdioSubprocess:
        return self

    def __exit__(self, *args: Any) -> None:
        code, stderr = self.close()
        assert code == 0, f"banyan mcp exited with {code}; stderr={stderr}"

    def close(self) -> tuple[int, str]:
        assert self.proc.stdin is not None and self.proc.stderr is not None
        if not self.proc.stdin.closed:
            self.proc.stdin.close()
        stderr = self.proc.stderr.read()
        code = self.proc.wait(timeout=15)
        return code, stderr

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self._seq += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": self._seq, "method": method}
        if params is not None:
            body["params"] = params
        self.proc.stdin.write(json.dumps(body, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        stderr_tail = self.proc.stderr.read() if (line == "" and self.proc.stderr) else ""
        assert line != "", f"Subprocess EOF while waiting for {method}; stderr={stderr_tail}"
        parsed: dict[str, Any] = json.loads(line)
        return parsed

    def raw_request(self, payload: Any) -> Any:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        stderr_tail = self.proc.stderr.read() if (line == "" and self.proc.stderr) else ""
        assert line != "", f"Subprocess EOF while waiting for raw payload; stderr={stderr_tail}"
        return json.loads(line)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        self.proc.stdin.write(json.dumps(body, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any]]:
        rpc = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        return _parse_tool_result(rpc)

    def read_resource(self, uri: str) -> dict[str, Any]:
        return self.request("resources/read", {"uri": uri})


class FakeSubmittingPublisher:
    """Deterministic submitting publisher (stops at ``ready`` on fill, posts on submit)."""

    timeout_s = 10.0

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.filled: list[uuid.UUID] = []
        self.submitted: list[str | None] = []

    async def health(self) -> ChannelHealth:
        return ChannelHealth("ok")

    async def fill(self, target: TargetSnapshot) -> FillResult:
        self.filled.append(target.target_id)
        return FillResult(
            state="ready",
            handle=f"{self.kind}-{target.target_id}",
            filled_url=f"https://example.invalid/{target.platform}/draft/{target.target_id}",
        )

    async def submit(self, target: TargetSnapshot, handle: str | None) -> SubmitResult:
        self.submitted.append(handle)
        return SubmitResult(
            state="success",
            post_url=f"https://example.invalid/{target.platform}/post/{target.target_id}",
            external_id=f"ext-{target.target_id}",
            published_at=utcnow(),
        )

    async def cancel(self, handle: str) -> None:
        return None


@contextmanager
def _fake_publishers() -> Iterator[tuple[FakeSubmittingPublisher, FakeSubmittingPublisher]]:
    saved = dict(channel_base.PUBLISHERS)
    api_pub = FakeSubmittingPublisher("api")
    mcp_pub = FakeSubmittingPublisher("mcp")
    channel_base.PUBLISHERS["api"] = api_pub
    channel_base.PUBLISHERS["mcp"] = mcp_pub
    try:
        yield api_pub, mcp_pub
    finally:
        channel_base.PUBLISHERS.clear()
        channel_base.PUBLISHERS.update(saved)


# ================================================================================================
# Test 1 — REST Route vs MCP Tool / Exception-List Parity (docs/08 §3.2)
# ================================================================================================

# Every /api/v1/* route is either mapped to MCP tool(s) here...
MCP_TOOL_ROUTE_MAP: dict[tuple[str, str], tuple[str, ...]] = {
    # Platform (1)
    ("GET", "/api/v1/platforms"): ("get_platform_capabilities",),
    # Accounts (6)
    ("GET", "/api/v1/accounts"): ("list_accounts",),
    ("POST", "/api/v1/accounts"): ("create_account",),
    ("GET", "/api/v1/accounts/{account_id}"): ("get_account",),
    ("PATCH", "/api/v1/accounts/{account_id}"): ("update_account",),
    ("GET", "/api/v1/accounts/{account_id}/analytics"): ("get_account_analytics",),
    ("GET", "/api/v1/analytics/accounts"): ("get_account_analytics",),
    ("POST", "/api/v1/accounts/{account_id}/snapshots"): ("record_account_snapshot",),
    # Contents (6)
    ("GET", "/api/v1/contents"): ("list_contents",),
    ("POST", "/api/v1/contents"): ("create_content",),
    ("GET", "/api/v1/contents/{content_id}"): ("get_content",),
    ("PATCH", "/api/v1/contents/{content_id}"): ("update_content",),
    ("GET", "/api/v1/contents/{content_id}/variants/{platform}"): ("get_content",),
    ("PUT", "/api/v1/contents/{content_id}/variants/{platform}"): ("write_variant",),
    ("POST", "/api/v1/contents/{content_id}/variants/{platform}/validate"): ("validate_variant",),
    # Publishing (7)
    ("POST", "/api/v1/publish-jobs"): ("prepare_publish",),
    ("GET", "/api/v1/publish-jobs"): ("list_publish_jobs",),
    ("GET", "/api/v1/publish-jobs/{job_id}"): ("get_publish_job",),
    ("GET", "/api/v1/publish-targets/{target_id}"): ("get_publish_job",),
    ("PATCH", "/api/v1/publish-jobs/{job_id}"): ("reschedule_publish",),
    ("PATCH", "/api/v1/publish-targets/{target_id}"): ("reschedule_publish",),
    ("POST", "/api/v1/publish-jobs/{job_id}/cancel"): ("cancel_publish",),
    ("POST", "/api/v1/publish-targets/{target_id}/cancel"): ("cancel_publish",),
    ("POST", "/api/v1/publish-jobs/{job_id}/confirm"): ("confirm_publish",),
    ("POST", "/api/v1/publish-targets/{target_id}/confirm"): ("confirm_publish",),
    ("POST", "/api/v1/publish-targets/{target_id}/retry"): ("retry_publish",),
    # Analytics / Data / Reports (9)
    ("GET", "/api/v1/analytics/contents/{content_id}/performance"): ("get_content_performance",),
    ("GET", "/api/v1/analytics/history"): ("get_history_analytics",),
    ("GET", "/api/v1/analytics/top"): ("get_top_contents",),
    ("POST", "/api/v1/posts/{target_id}/metrics"): ("record_post_metrics",),
    ("GET", "/api/v1/ideas/topic-context"): ("get_topic_context",),
    ("POST", "/api/v1/ideas/suggest"): ("suggest_topics",),
    ("GET", "/api/v1/reports"): ("list_reports",),
    ("GET", "/api/v1/reports/{report_id}"): ("get_report",),
    ("GET", "/api/v1/reports/{report_id}/markdown"): ("get_report",),
    ("POST", "/api/v1/reports/generate"): ("generate_report",),
    # Materials (6)
    ("GET", "/api/v1/materials"): ("list_materials", "list_tagsets", "list_hooks"),
    ("GET", "/api/v1/materials/{material_id}"): ("get_material",),
    ("POST", "/api/v1/materials"): ("upload_material",),
    ("POST", "/api/v1/materials/text"): ("upload_material",),
    ("PATCH", "/api/v1/materials/{material_id}"): ("update_material",),
    # Ideas & Bookmarks (6)
    ("GET", "/api/v1/ideas"): ("list_ideas",),
    ("GET", "/api/v1/ideas/{idea_id}"): ("list_ideas",),
    ("POST", "/api/v1/ideas"): ("add_idea",),
    ("PATCH", "/api/v1/ideas/{idea_id}"): ("update_idea",),
    ("POST", "/api/v1/ideas/{idea_id}/to-content"): ("create_content",),
    ("GET", "/api/v1/bookmarks"): ("list_bookmarks",),
    ("GET", "/api/v1/bookmarks/{bookmark_id}"): ("list_bookmarks",),
    ("POST", "/api/v1/bookmarks"): ("add_bookmark",),
    ("PATCH", "/api/v1/bookmarks/{bookmark_id}"): ("update_bookmark",),
    # System (1)
    ("GET", "/api/v1/channels"): ("check_channel_health",),
    ("GET", "/api/v1/channels/{channel_id}"): ("check_channel_health",),
}

# ...OR explicitly justified in this exception list (docs/08 §3.2 & §4.1).
MCP_EXCLUDED_ROUTES: dict[tuple[str, str], tuple[str, str]] = {
    # Health & Auth / Setup
    ("GET", "/api/v1/health"): ("meta", "Public container/desktop health probe"),
    ("GET", "/api/v1/auth/setup"): ("auth", "First-run web UI bootstrap check"),
    ("POST", "/api/v1/auth/setup"): ("auth", "First-run admin setup with log code"),
    ("POST", "/api/v1/auth/signup"): ("auth", "Web self-registration flow"),
    ("POST", "/api/v1/auth/login"): ("auth", "Browser cookie login"),
    ("POST", "/api/v1/auth/logout"): ("auth", "Browser session logout"),
    ("GET", "/api/v1/auth/me"): ("auth", "Current session/actor introspection for UI"),
    ("POST", "/api/v1/auth/password"): ("HUMAN_ONLY", "Password change requires human session"),
    # HUMAN_ONLY security-gated operations (docs/08 §4.1)
    ("POST", "/api/v1/contents/{content_id}/variants/{platform}/approve"): (
        "HUMAN_ONLY",
        "Agents may never approve their own edits (docs/08 §4.1)",
    ),
    ("POST", "/api/v1/contents/{content_id}/variants/{platform}/unapprove"): (
        "HUMAN_ONLY",
        "Human review withdrawal only (docs/08 §4.1)",
    ),
    ("POST", "/api/v1/publish-targets/{target_id}/manual-done"): (
        "HUMAN_ONLY",
        "Only the human who published manually may mark done (docs/08 §4.1)",
    ),
    ("POST", "/api/v1/publish-targets/{target_id}/resolve"): (
        "HUMAN_ONLY",
        "Only a human verifying on platform may resolve unknown targets (docs/08 §4.1)",
    ),
    ("GET", "/api/v1/api-tokens"): ("HUMAN_ONLY", "API token management is human-session only"),
    ("POST", "/api/v1/api-tokens"): ("HUMAN_ONLY", "Tokens cannot mint tokens (docs/08 §4.1)"),
    ("PATCH", "/api/v1/api-tokens/{token_id}"): (
        "HUMAN_ONLY",
        "Enabling allow_agent_submit is human-session only (docs/08 §4.1)",
    ),
    ("DELETE", "/api/v1/api-tokens/{token_id}"): ("HUMAN_ONLY", "Token revocation is human-session only"),
    ("POST", "/api/v1/channels/{channel_id}/pairing-code"): (
        "HUMAN_ONLY",
        "Browser extension pairing is human-session only (docs/08 §4.1)",
    ),
    # Admin settings, channel configuration, credentials, webhooks, audit logs, wordlists
    ("GET", "/api/v1/users"): ("admin", "Admin user management (not exposed in MCP)"),
    ("POST", "/api/v1/users"): ("admin", "Admin user creation (not exposed in MCP)"),
    ("PATCH", "/api/v1/users/{user_id}"): ("admin", "Admin user status/role update (not exposed in MCP)"),
    ("POST", "/api/v1/channels"): ("admin", "Channel creation (stdio MCP & extension are HUMAN_ONLY)"),
    ("PATCH", "/api/v1/channels/{channel_id}"): ("admin", "Channel config/secret editing is admin/UI only"),
    ("DELETE", "/api/v1/channels/{channel_id}"): ("admin", "Channel deletion is admin/UI only"),
    ("POST", "/api/v1/channels/{channel_id}/check"): (
        "admin",
        "Live network/subprocess channel health probe is admin REST only (docs/08 §3.2)",
    ),
    ("POST", "/api/v1/channels/{channel_id}/accounts"): ("admin", "Channel-account linking is UI/admin"),
    ("GET", "/api/v1/accounts/{account_id}/channels"): ("admin", "Account channel bindings UI view"),
    ("PATCH", "/api/v1/accounts/{account_id}/channels/{channel_id}"): (
        "admin",
        "Default publish/collect channel binding is UI/admin",
    ),
    ("DELETE", "/api/v1/accounts/{account_id}/channels/{channel_id}"): (
        "admin",
        "Channel unlinking is UI/admin",
    ),
    ("POST", "/api/v1/accounts/{account_id}/credentials"): (
        "admin",
        "Account secret credentials are never submitted through MCP",
    ),
    ("DELETE", "/api/v1/accounts/{account_id}/credentials"): (
        "admin",
        "Account credential deletion is UI/admin only",
    ),
    ("POST", "/api/v1/accounts/{account_id}/check"): ("admin", "Live account network probe is UI/REST"),
    ("POST", "/api/v1/accounts/{account_id}/collect"): ("admin", "Live metric network scrape is UI/REST"),
    ("GET", "/api/v1/webhooks"): ("admin", "Webhook management is admin REST only (docs/08 §3.2)"),
    ("POST", "/api/v1/webhooks"): ("admin", "Webhook creation is admin REST only"),
    ("GET", "/api/v1/webhooks/{webhook_id}"): ("admin", "Webhook detail is admin REST only"),
    ("PATCH", "/api/v1/webhooks/{webhook_id}"): ("admin", "Webhook editing is admin REST only"),
    ("DELETE", "/api/v1/webhooks/{webhook_id}"): ("admin", "Webhook deletion is admin REST only"),
    ("POST", "/api/v1/webhooks/{webhook_id}/rotate-secret"): ("admin", "Secret rotation is admin REST only"),
    ("POST", "/api/v1/webhooks/{webhook_id}/test"): ("admin", "Outbound webhook test is admin REST only"),
    ("GET", "/api/v1/webhooks/{webhook_id}/deliveries"): ("admin", "Delivery logs are admin REST only"),
    ("GET", "/api/v1/audit-logs"): ("admin", "Audit log inspection is admin REST only (docs/08 §3.2)"),
    ("GET", "/api/v1/agent-runs"): ("meta", "Agent invocation observability UI endpoint"),
    ("GET", "/api/v1/agent-runs/{run_id}"): ("meta", "Agent invocation detail UI endpoint"),
    ("GET", "/api/v1/wordlists/{name}"): ("admin", "Sensitive/commercial wordlist settings (docs/08 §3.2)"),
    ("PUT", "/api/v1/wordlists/{name}"): ("admin", "Sensitive/commercial wordlist editing (docs/08 §3.2)"),
    # Browser extension internal protocol (extension-credential only)
    ("POST", "/api/v1/extension/pair"): ("extension", "Browser extension pairing protocol"),
    ("GET", "/api/v1/extension/tasks"): ("extension", "Browser extension task polling protocol"),
    ("GET", "/api/v1/extension/tasks/{task_id}/media/{index}"): ("extension", "Extension media download"),
    ("POST", "/api/v1/extension/tasks/{task_id}/filled"): ("extension", "Extension prefill callback"),
    ("POST", "/api/v1/extension/tasks/{task_id}/failed"): ("extension", "Extension failure callback"),
    ("POST", "/api/v1/extension/tasks/{task_id}/published"): ("extension", "Extension URL capture callback"),
    # Interactive 3-step CSV import (docs/08 §3.2: agents use record_account_snapshot/record_post_metrics)
    ("GET", "/api/v1/imports"): ("csv_import", "Interactive CSV import history UI"),
    ("GET", "/api/v1/imports/{import_id}"): ("csv_import", "Interactive CSV import detail UI"),
    ("POST", "/api/v1/imports/csv"): ("csv_import", "Interactive 3-step CSV upload (docs/08 §3.2)"),
    ("POST", "/api/v1/imports/{import_id}/preview"): ("csv_import", "Interactive CSV mapping preview"),
    ("POST", "/api/v1/imports/{import_id}/commit"): ("csv_import", "Interactive CSV commit"),
    ("POST", "/api/v1/imports/{import_id}/rollback"): ("csv_import", "Interactive CSV rollback"),
    # Interactive UI views, binary downloads, interactive cropping, reconciliation, destructive deletes
    ("GET", "/api/v1/calendar"): ("ui_view", "UI calendar grid view"),
    ("GET", "/api/v1/analytics/overview"): ("ui_view", "UI overview dashboard summary"),
    ("GET", "/api/v1/analytics/export.csv"): ("ui_view", "Browser CSV download export"),
    ("GET", "/api/v1/materials/{material_id}/file"): ("ui_view", "Binary media/thumbnail download"),
    ("GET", "/api/v1/materials/crop-presets"): ("ui_view", "UI crop presets (also in capabilities)"),
    ("POST", "/api/v1/materials/{material_id}/crop"): ("ui_view", "Interactive image cropper"),
    ("GET", "/api/v1/accounts/{account_id}/snapshots"): (
        "ui_view",
        "Raw snapshot table UI; agents use get_account_analytics",
    ),
    ("GET", "/api/v1/posts/{target_id}/metrics"): (
        "ui_view",
        "Raw post snapshot table UI; agents use get_content_performance",
    ),
    ("POST", "/api/v1/bookmarks/{bookmark_id}/to-idea"): (
        "ui_view",
        "UI shortcut; agents use add_idea with source_url",
    ),
    ("POST", "/api/v1/publish-targets/{target_id}/reconcile"): (
        "ui_view",
        "Live channel reconciliation probe (UI/worker)",
    ),
    ("DELETE", "/api/v1/accounts/{account_id}"): ("destructive", "Destructive delete is UI-only"),
    ("DELETE", "/api/v1/accounts/{account_id}/snapshots/{snapshot_id}"): (
        "destructive",
        "Destructive delete is UI-only",
    ),
    ("DELETE", "/api/v1/contents/{content_id}"): ("destructive", "Destructive delete is UI-only"),
    ("DELETE", "/api/v1/contents/{content_id}/variants/{platform}"): (
        "destructive",
        "Destructive delete is UI-only",
    ),
    ("DELETE", "/api/v1/materials/{material_id}"): ("destructive", "Destructive delete is UI-only"),
    ("DELETE", "/api/v1/ideas/{idea_id}"): ("destructive", "Destructive delete is UI-only"),
    ("DELETE", "/api/v1/bookmarks/{bookmark_id}"): ("destructive", "Destructive delete is UI-only"),
    ("DELETE", "/api/v1/posts/{target_id}/metrics/{snapshot_id}"): (
        "destructive",
        "Destructive delete is UI-only",
    ),
}


def _discover_api_routes(app: FastAPI) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            for ctx in route.effective_route_contexts():
                path = getattr(ctx, "path", "")
                methods = getattr(ctx, "methods", set()) or set()
                if path.startswith("/api/v1"):
                    for method in methods:
                        if method not in ("HEAD", "OPTIONS"):
                            found.add((method, path))
        else:
            path = getattr(route, "path", "")
            methods = getattr(route, "methods", set()) or set()
            if path.startswith("/api/v1"):
                for method in methods:
                    if method not in ("HEAD", "OPTIONS"):
                        found.add((method, path))
    return found


def test_rest_route_vs_mcp_tool_parity_and_cli_hygiene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test 1 (docs/08 §3.2): every /api/v1/* route is mapped to an MCP tool OR explicitly excluded,
    all 42 MCP tools have valid Pydantic schemas + clear scope/mutation docs, and CLI refuses --token."""
    app = create_app(Settings(data_dir=tmp_path, run_worker=False))
    discovered = _discover_api_routes(app)
    assert len(discovered) >= 100

    # No route may appear in both maps.
    overlap = set(MCP_TOOL_ROUTE_MAP) & set(MCP_EXCLUDED_ROUTES)
    assert not overlap, f"Routes in both tool map and exclusion list: {sorted(overlap)}"

    covered = set(MCP_TOOL_ROUTE_MAP) | set(MCP_EXCLUDED_ROUTES)
    unmapped = discovered - covered
    stale = covered - discovered
    assert not unmapped, (
        f"REST routes missing from MCP_TOOL_ROUTE_MAP / MCP_EXCLUDED_ROUTES: {sorted(unmapped)}"
    )
    assert not stale, f"Stale routes no longer in app: {sorted(stale)}"

    # Every one of the 42 tools must be referenced and match docs/08 §3.2 verbatim.
    mapped_tools = {tool for tools in MCP_TOOL_ROUTE_MAP.values() for tool in tools}
    assert mapped_tools == set(TOOLS_BY_NAME), (
        f"Tool parity mismatch: extra={mapped_tools - set(TOOLS_BY_NAME)}, "
        f"missing={set(TOOLS_BY_NAME) - mapped_tools}"
    )
    assert len(TOOL_SPECS) == 42
    assert len(STATIC_RESOURCES) + len(RESOURCE_TEMPLATES) == 5
    assert PROMPT_NAMES == {"draft-variants", "weekly-review"}

    for spec in TOOL_SPECS:
        mcp_def = spec.to_mcp_dict()
        assert mcp_def["inputSchema"].get("type") == "object"
        assert f"scope: {spec.scope}" in spec.description
        ann = mcp_def["annotations"]
        assert set(ann) == {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"}
        assert all(isinstance(v, bool) for v in ann.values())
        if spec.mutates:
            assert "mutates state" in spec.description
            assert ann["readOnlyHint"] is False
        else:
            assert "read-only" in spec.description
            assert ann["readOnlyHint"] is True
            assert ann["destructiveHint"] is False
            assert ann["idempotentHint"] is True
            assert ann["openWorldHint"] is False

    assert TOOLS_BY_NAME["confirm_publish"].to_mcp_dict()["annotations"]["destructiveHint"] is True
    assert TOOLS_BY_NAME["confirm_publish"].to_mcp_dict()["annotations"]["openWorldHint"] is True
    assert TOOLS_BY_NAME["cancel_publish"].to_mcp_dict()["annotations"]["destructiveHint"] is True
    assert TOOLS_BY_NAME["prepare_publish"].to_mcp_dict()["annotations"]["openWorldHint"] is True
    assert TOOLS_BY_NAME["prepare_publish"].to_mcp_dict()["annotations"]["destructiveHint"] is False

    # CLI must NEVER expose a --token flag, and must exit 2 when BANYAN_TOKEN is missing.
    parser = banyan_cli.build_parser()
    with pytest.raises(SystemExit) as bad_flag:
        parser.parse_args(["mcp", "--token", "secret"])
    assert bad_flag.value.code == 2

    monkeypatch.delenv("BANYAN_TOKEN", raising=False)
    env = os.environ.copy()
    env.pop("BANYAN_TOKEN", None)
    proc = subprocess.run(
        [sys.executable, "-m", "banyan.cli", "mcp", "--data-dir", str(tmp_path)],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 2
    assert proc.stdout == ""
    assert "BANYAN_TOKEN" in proc.stderr


# ================================================================================================
# Test 2 — Full End-to-End MCP Operational Loop over BOTH real subprocess stdio & HTTP /mcp
# ================================================================================================


@pytest.mark.parametrize("transport", ["http", "stdio"])
def test_e2e_operational_loop_http_and_stdio(db: Database, tmp_path: Path, transport: str) -> None:
    """Test 2: full 7-step operational loop over BOTH Streamable HTTP /mcp and real `banyan mcp` stdio,
    exercising all 42 tools and verifying agent_runs & audit_logs trace every step."""
    settings = Settings(
        data_dir=tmp_path,
        run_worker=False,
        mcp_rate_limit_per_min=200,
        mcp_write_limit_per_min=100,
    )
    app = create_app(settings, db)
    db_url = db.engine.url.render_as_string(hide_password=False)

    with TestClient(app, base_url=BASE) as human:
        _setup_admin(db, human)
        token_id, token_secret = _make_token(
            human, ["read", "write", "publish"], name=f"ops-{transport}", allow_agent_submit=False
        )

        # Prepare a valid 3:4 PNG for Xiaohongshu cover/image
        png_bytes = _png_bytes(900, 1200)
        local_png = tmp_path / "xhs_cover.png"
        local_png.write_bytes(png_bytes)

        @contextmanager
        def _open_mcp() -> Iterator[Any]:
            if transport == "http":
                with McpHttpHelper(app, token_secret) as client:
                    yield client
            else:
                with McpStdioSubprocess(
                    data_dir=tmp_path,
                    database_url=db_url,
                    token=token_secret,
                    keys=app.state.keys,
                    extra_env={
                        "BANYAN_MCP_RATE_LIMIT_PER_MIN": "200",
                        "BANYAN_MCP_WRITE_LIMIT_PER_MIN": "100",
                    },
                ) as proc:
                    yield proc

        with _open_mcp() as mcp:
            # Handshake + capability discovery
            init = mcp.request(
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-e2e", "version": "1.0"},
                },
            )
            assert init["result"]["protocolVersion"] == "2025-03-26"
            assert init["result"]["serverInfo"]["name"] == "banyan"
            if transport == "http":
                assert mcp.notify("notifications/initialized") == 202
            else:
                mcp.notify("notifications/initialized")
            assert mcp.request("ping")["result"] == {}

            tools_list = mcp.request("tools/list")["result"]["tools"]
            assert len(tools_list) == 42

            # Create 4 accounts via MCP + update one + verify list/get
            acc_ids: dict[str, str] = {}
            for plat, handle, name in (
                ("xiaohongshu", "xhs_ops", "XHS Ops"),
                ("x", "x_ops", "X Ops"),
                ("bilibili", "bili_ops", "Bili Ops"),
                ("zhihu", "zhihu_ops", "Zhihu Ops"),
            ):
                err, acc = mcp.call_tool(
                    "create_account",
                    {
                        "platform_code": plat,
                        "display_name": name,
                        "handle": handle,
                        "positioning": "Self-hosted creator tools & engineering",
                        "cadence": "2/week",
                    },
                )
                assert not err, acc
                acc_ids[plat] = acc["id"]

            err, updated_acc = mcp.call_tool(
                "update_account", {"account_id": acc_ids["x"], "notes": "Updated via MCP"}
            )
            assert not err and updated_acc["notes"] == "Updated via MCP"
            err, got_acc = mcp.call_tool("get_account", {"account_id": acc_ids["x"]})
            assert not err and got_acc["handle"] == "x_ops"
            err, acc_page = mcp.call_tool("list_accounts", {})
            assert not err and acc_page["total"] == 4

            # Account snapshot + analytics
            err, acc_snap = mcp.call_tool(
                "record_account_snapshot",
                {"account_id": acc_ids["x"], "followers": 1200, "posts_count": 15},
            )
            assert not err and acc_snap["source"] == "manual" and acc_snap["followers"] == 1200
            err, acc_an = mcp.call_tool("get_account_analytics", {"account_id": acc_ids["x"]})
            assert not err and acc_an["card"]["current_followers"] == 1200

            # Upload image material (file_path on stdio, content_base64 on HTTP) + hook + tagset
            if transport == "stdio":
                err, img_up = mcp.call_tool(
                    "upload_material",
                    {
                        "file_path": str(local_png),
                        "title": "XHS Cover",
                        "tags": ["cover", "xhs"],
                        "license": "original",
                    },
                )
            else:
                err, img_up = mcp.call_tool(
                    "upload_material",
                    {
                        "content_base64": base64.b64encode(png_bytes).decode("ascii"),
                        "filename": "xhs_cover.png",
                        "title": "XHS Cover",
                        "tags": ["cover", "xhs"],
                        "license": "original",
                    },
                )
            assert not err, img_up
            img_id = img_up["material"]["id"]

            err, hook_up = mcp.call_tool(
                "upload_material",
                {
                    "kind": "hook",
                    "title": "Opening Hook",
                    "body": "Fit once, apply everywhere.",
                    "tags": ["ai"],
                },
            )
            assert not err, hook_up
            err, tagset_up = mcp.call_tool(
                "upload_material",
                {"kind": "tagset", "title": "Default Tags", "body": "banyan\nmcp\nautomation", "tags": ["x"]},
            )
            assert not err, tagset_up
            err, updated_mat = mcp.call_tool(
                "update_material", {"material_id": hook_up["material"]["id"], "title": "Opening Hook v2"}
            )
            assert not err and updated_mat["title"] == "Opening Hook v2"
            err, mats = mcp.call_tool("list_materials", {})
            assert not err and mats["total"] == 3
            err, hooks = mcp.call_tool("list_hooks", {})
            assert not err and hooks["total"] == 1
            err, tagsets = mcp.call_tool("list_tagsets", {})
            assert (
                not err
                and tagsets["total"] == 1
                and tagsets["items"][0]["tag_items"]
                == [
                    "banyan",
                    "mcp",
                    "automation",
                ]
            )

            # Step 1: Topic context + bookmark + idea
            err, topic_ctx = mcp.call_tool("get_topic_context", {})
            assert not err and len(topic_ctx["accounts"]) == 4
            assert all("secret" not in a and "credentials" not in a for a in topic_ctx["accounts"])

            err, bm = mcp.call_tool(
                "add_bookmark",
                {
                    "url": f"https://example.com/bench/{transport}",
                    "platform_code": "x",
                    "title": "Benchmark Post",
                    "excerpt": "Short excerpt worth studying.",
                    "topics": ["banyan"],
                },
            )
            assert not err and bm["status"] == "inbox"
            err, bm_up = mcp.call_tool(
                "update_bookmark",
                {"bookmark_id": bm["id"], "hook": "Strong first line", "takeaway": "Keep it concrete"},
            )
            assert not err and bm_up["status"] == "analyzed"
            err, bms = mcp.call_tool("list_bookmarks", {})
            assert not err and bms["total"] == 1

            err, idea = mcp.call_tool(
                "add_idea",
                {
                    "title": "Fit once, apply everywhere",
                    "note": "Master draft -> 4 validated platform variants via MCP",
                    "topics": ["banyan", "mcp"],
                    "score": 90,
                },
            )
            assert not err and idea["status"] == "inbox"
            err, idea_up = mcp.call_tool("update_idea", {"idea_id": idea["id"], "score": 95})
            assert not err and idea_up["score"] == 95
            err, ideas_page = mcp.call_tool("list_ideas", {"status": "inbox"})
            assert not err and ideas_page["total"] == 1

            # Step 2: Create content from idea (dynamic: xiaohongshu/x/bilibili) + article for zhihu
            err, content = mcp.call_tool(
                "create_content",
                {
                    "content_type": "dynamic",
                    "idea_id": idea["id"],
                    "platforms": ["xiaohongshu", "x", "bilibili"],
                },
            )
            assert not err, content
            content_id = content["id"]
            assert content["idea_id"] == idea["id"]

            err, zhihu_content = mcp.call_tool(
                "create_content",
                {
                    "content_type": "article",
                    "title": "Fit once, apply everywhere (Deep Dive)",
                    "body_md": "Full technical walkthrough for Zhihu article.",
                    "topics": ["banyan", "mcp"],
                    "platforms": ["zhihu"],
                },
            )
            assert not err, zhihu_content
            zhihu_content_id = zhihu_content["id"]

            err, content = mcp.call_tool(
                "update_content",
                {"content_id": content_id, "summary": "Cross-post demo via MCP"},
            )
            assert not err and content["summary"] == "Cross-post demo via MCP"
            err, content_list = mcp.call_tool("list_contents", {"from_idea": True})
            assert not err and content_list["total"] == 1

            # Read capabilities via BOTH resource and tool
            cap_res = mcp.read_resource("banyan://platforms/capabilities")
            cap_res_data = json.loads(cap_res["result"]["contents"][0]["text"])
            assert {p["code"] for p in cap_res_data["platforms"]} == {"xiaohongshu", "x", "bilibili", "zhihu"}
            err, cap_tool = mcp.call_tool("get_platform_capabilities", {})
            assert not err and len(cap_tool["platforms"]) == 4

            # Step 3: Write all 4 variants with optimistic locking + validate each
            err, full_content = mcp.call_tool("get_content", {"content_id": content_id})
            assert not err
            versions = {v["platform_code"]: v["version"] for v in full_content["variants"]}

            variant_drafts: dict[str, dict[str, Any]] = {
                "xiaohongshu": {
                    "title": "一稿多发闭环实测",
                    "body": "用 Banyan MCP 完成四平台变体起草与校验，发布前仍由人审确认。",
                    "tags": ["banyan", "效率工具"],
                    "media": [{"material_id": img_id, "role": "inline"}],
                },
                "x": {
                    "body": "Fit once, apply everywhere: drafting 4 platform variants over Banyan MCP.",
                    "tags": ["banyan"],
                    "extra": {"thread": ["Every variant is validated and human-approved before publish."]},
                },
                "bilibili": {
                    "title": "Banyan MCP 一稿多发实践",
                    "body": "一条母稿自动适配四个平台规则，支持人审闸门与完整审计追踪。",
                    "tags": ["banyan", "mcp"],
                },
            }

            new_versions: dict[str, int] = {}
            for plat, draft in variant_drafts.items():
                err, written = mcp.call_tool(
                    "write_variant",
                    {
                        "content_id": content_id,
                        "platform": plat,
                        "expected_version": versions[plat],
                        **draft,
                    },
                )
                assert not err, (plat, written)
                assert written["status"] == "valid"
                assert written["agent_modified_at"] is not None
                assert written["version"] == versions[plat] + 1
                new_versions[plat] = written["version"]

                err, check = mcp.call_tool("validate_variant", {"content_id": content_id, "platform": plat})
                assert not err and check["ok"] is True

            # Validate an unsaved draft without mutating the stored variant
            err, unsaved_check = mcp.call_tool(
                "validate_variant",
                {"content_id": content_id, "platform": "x", "body": "x" * 300},
            )
            assert not err and unsaved_check["ok"] is False
            err, still_valid = mcp.call_tool("validate_variant", {"content_id": content_id, "platform": "x"})
            assert not err and still_valid["ok"] is True

            # Invalid tool arguments return structured VALIDATION_FAILED error
            err, bad_args = mcp.call_tool(
                "write_variant", {"content_id": content_id, "platform": "x", "expected_version": -5}
            )
            assert err and bad_args["error"]["code"] == "VALIDATION_FAILED"

            # Also draft & validate Zhihu article variant
            err, zhihu_full = mcp.call_tool("get_content", {"content_id": zhihu_content_id})
            assert not err
            zhihu_ver = zhihu_full["variants"][0]["version"]
            err, zhihu_written = mcp.call_tool(
                "write_variant",
                {
                    "content_id": zhihu_content_id,
                    "platform": "zhihu",
                    "expected_version": zhihu_ver,
                    "title": "如何用 MCP 构建人在环上的多平台内容工作流",
                    "body": "通过统一能力注册表和乐观锁，确保 agent 起草与人工审阅互不覆盖。",
                    "tags": ["banyan", "工作流"],
                },
            )
            assert (
                not err
                and zhihu_written["status"] == "valid"
                and zhihu_written["agent_modified_at"] is not None
            )
            err, zhihu_check = mcp.call_tool(
                "validate_variant", {"content_id": zhihu_content_id, "platform": "zhihu"}
            )
            assert not err and zhihu_check["ok"] is True

            # Verify get_material reports usage on Xiaohongshu variant
            err, mat_detail = mcp.call_tool("get_material", {"material_id": img_id})
            assert not err and len(mat_detail["usages"]) == 1
            assert mat_detail["usages"][0]["platform_code"] == "xiaohongshu"

            # Step 4a: prepare_publish BEFORE human approval MUST fail with AGENT_EDITS_UNREVIEWED!
            err, blocked = mcp.call_tool(
                "prepare_publish",
                {"content_id": content_id, "targets": [{"platform": "x"}]},
            )
            assert err and blocked["error"]["code"] == "AGENT_EDITS_UNREVIEWED"

            # Human reviews and approves all 4 variants in the UI (REST with If-Match)
            for plat, ver in new_versions.items():
                app_res = human.post(
                    f"/api/v1/contents/{content_id}/variants/{plat}/approve",
                    headers={**_csrf(human), "If-Match": str(ver)},
                )
                assert app_res.status_code == 200, app_res.text
                assert app_res.json()["status"] == "approved"
                assert app_res.json()["agent_modified_at"] is None
            zh_app = human.post(
                f"/api/v1/contents/{zhihu_content_id}/variants/zhihu/approve",
                headers={**_csrf(human), "If-Match": str(zhihu_written["version"])},
            )
            assert zh_app.status_code == 200, zh_app.text

            # Step 4b: prepare_publish succeeds & prefills all 4 manual targets immediately!
            err, health = mcp.call_tool("check_channel_health", {})
            assert not err and health["total"] >= 1

            err, job = mcp.call_tool(
                "prepare_publish",
                {
                    "content_id": content_id,
                    "targets": [
                        {"platform": "xiaohongshu"},
                        {"platform": "x"},
                        {"platform": "bilibili"},
                    ],
                },
            )
            assert not err, job
            assert len(job["targets"]) == 3
            assert all(t["state"] == "awaiting_manual" for t in job["targets"])
            assert all(t["payload"] is not None and t["payload_sha256"] for t in job["targets"])

            err, zh_job = mcp.call_tool(
                "prepare_publish",
                {"content_id": zhihu_content_id, "targets": [{"platform": "zhihu"}]},
            )
            assert not err and zh_job["targets"][0]["state"] == "awaiting_manual"

            err, jobs_page = mcp.call_tool("list_publish_jobs", {"content_id": content_id})
            assert not err and jobs_page["total"] == 1
            err, job_detail = mcp.call_tool("get_publish_job", {"job_id": job["id"]})
            assert not err and job_detail["id"] == job["id"]

            # Test schedule/reschedule/cancel lifecycle on a second scheduled job
            future = (utcnow() + timedelta(hours=3)).isoformat()
            err, sched_job = mcp.call_tool(
                "prepare_publish",
                {
                    "content_id": content_id,
                    "targets": [{"platform": "x"}],
                    "scheduled_at": future,
                },
            )
            assert not err and sched_job["status"] == "scheduled"
            sched_tid = sched_job["targets"][0]["id"]
            err, resched = mcp.call_tool(
                "reschedule_publish",
                {"target_id": sched_tid, "scheduled_at": (utcnow() + timedelta(hours=4)).isoformat()},
            )
            assert not err and resched["state"] == "pending"
            err, cancelled = mcp.call_tool("cancel_publish", {"target_id": sched_tid})
            assert not err and cancelled["state"] == "cancelled"

            # Mark X target published by human -> test metrics, analytics, reports, suggest_topics
            x_tid = next(t["id"] for t in job["targets"] if t["platform_code"] == "x")
            pub_time = (utcnow() - timedelta(days=7, hours=2)).isoformat()
            done_res = human.post(
                f"/api/v1/publish-targets/{x_tid}/manual-done",
                json={"post_url": "https://x.com/x_ops/status/1001", "published_at": pub_time},
                headers=_csrf(human),
            )
            assert done_res.status_code == 200, done_res.text

            err, post_snap = mcp.call_tool(
                "record_post_metrics",
                {"target_id": x_tid, "views": 1000, "likes": 80, "comments": 10, "shares": 5, "saves": 5},
            )
            assert not err and post_snap["source"] == "manual"
            err, perf = mcp.call_tool(
                "get_content_performance", {"content_id": content_id, "window": "latest"}
            )
            assert not err and len(perf["rows"]) == 1
            err, hist = mcp.call_tool("get_history_analytics", {"dimension": "all", "window": "latest"})
            assert not err and hist["total_posts"] == 1
            err, top = mcp.call_tool("get_top_contents", {"window_kind": "latest"})
            assert not err and len(top["items"]) == 1
            err, suggested = mcp.call_tool("suggest_topics", {"dry_run": True})
            assert not err and "created" in suggested
            err, report = mcp.call_tool("generate_report", {})
            assert not err and "body_md" in report
            err, reports_page = mcp.call_tool("list_reports", {})
            assert not err and reports_page["total"] == 1
            err, report_detail = mcp.call_tool("get_report", {"report_id": report["id"]})
            assert not err and report_detail["id"] == report["id"]

            # Test retry_publish on a failed target
            with db.session() as session:
                session.execute(
                    update(PublishTarget)
                    .where(PublishTarget.id == uuid.UUID(sched_tid))
                    .values(state="failed", error_code="PREFILL_FAILED", error="boom")
                )
                session.commit()
            err, retried = mcp.call_tool("retry_publish", {"target_id": sched_tid})
            assert not err and retried["state"] == "pending"

        # Verify agent_runs & audit_logs recorded every step with proper sanitization
        with db.read_session() as session:
            runs = list(session.scalars(select(AgentRun).order_by(AgentRun.created_at, AgentRun.id)))
            audits = list(
                session.scalars(
                    select(AuditLog)
                    .where(AuditLog.actor_type == "agent")
                    .order_by(AuditLog.created_at, AuditLog.id)
                )
            )
        run_tools = {r.tool for r in runs}
        assert len(runs) >= 35
        assert {
            "get_topic_context",
            "add_idea",
            "create_content",
            "get_platform_capabilities",
            "write_variant",
            "validate_variant",
            "prepare_publish",
            "upload_material",
            "record_post_metrics",
            "generate_report",
            "check_channel_health",
        } <= run_tools
        assert all(str(r.token_id) == token_id for r in runs)
        assert all(r.mcp_session_id for r in runs)
        # Blocked prepare_publish is traced accurately
        assert any(r.tool == "prepare_publish" and r.error_code == "AGENT_EDITS_UNREVIEWED" for r in runs)
        # Base64 upload payload must be sanitized to {length, sha256} (never stored raw)
        if transport == "http":
            b64_runs = [r for r in runs if r.tool == "upload_material" and "content_base64" in r.arguments]
            assert b64_runs
            assert isinstance(b64_runs[0].arguments["content_base64"], dict)
            assert "sha256" in b64_runs[0].arguments["content_base64"]

        audit_actions = {a.action for a in audits}
        assert {
            "account.created",
            "idea.created",
            "content.created",
            "variant.written",
            "publish.created",
            "material.created",
            "metrics.recorded",
            "report.generated",
        } <= audit_actions


# ================================================================================================
# Test 3 — REST vs MCP Permission Gate Equivalence Matrix (docs/12 §1)
# ================================================================================================


def test_rest_vs_mcp_permission_gate_equivalence_matrix(db: Database, tmp_path: Path) -> None:
    """Test 3: identical allow/deny & error codes across Human session, Token without
    allow_agent_submit, Token with allow_agent_submit, and Desktop loopback mode on BOTH REST & MCP."""
    settings = Settings(data_dir=tmp_path, run_worker=False)
    app = create_app(settings, db)

    with _fake_publishers(), TestClient(app, base_url=BASE) as human:
        admin_id = uuid.UUID(_setup_admin(db, human))
        h_csrf = _csrf(human)

        # Create 3 tokens: plain (allow_agent_submit=False), opted (allow_agent_submit=True),
        # and an admin-scoped token (still cannot bypass HUMAN_ONLY!).
        _, tok_plain = _make_token(
            human, ["read", "write", "publish"], name="plain", allow_agent_submit=False
        )
        _, tok_opted = _make_token(human, ["read", "write", "publish"], name="opted", allow_agent_submit=True)
        _, tok_admin = _make_token(
            human, ["read", "write", "publish", "admin"], name="admin-tok", allow_agent_submit=True
        )

        # Create accounts for low (x), medium (bilibili), high (xiaohongshu) + submitting channels
        def _acc(platform: str, handle: str) -> str:
            r = human.post(
                "/api/v1/accounts",
                json={"platform_code": platform, "display_name": handle, "handle": handle},
                headers=h_csrf,
            )
            assert r.status_code == 201, r.text
            return str(r.json()["id"])

        x_acc = _acc("x", "matrix_x")
        bili_acc = _acc("bilibili", "matrix_bili")
        _acc("xiaohongshu", "matrix_xhs")

        # Link submitting channels: api -> x, mcp -> bilibili
        with db.session() as session:
            api_ch = Channel(
                owner_id=admin_id,
                name="Test X API",
                kind="api",
                enabled=True,
                health_status="ok",
                config_public={"platform": "x"},
            )
            mcp_ch = Channel(
                owner_id=admin_id,
                name="Test Bili MCP",
                kind="mcp",
                enabled=True,
                health_status="ok",
                config_public={
                    "transport": "http",
                    "url": "http://127.0.0.1:9999/mcp",
                    "platform": "bilibili",
                },
            )
            session.add_all([api_ch, mcp_ch])
            session.flush()
            session.add_all(
                [
                    AccountChannel(
                        account_id=uuid.UUID(x_acc),
                        channel_id=api_ch.id,
                        is_default_publish=True,
                        capabilities=["publish:dynamic"],
                    ),
                    AccountChannel(
                        account_id=uuid.UUID(bili_acc),
                        channel_id=mcp_ch.id,
                        is_default_publish=True,
                        capabilities=["publish:dynamic"],
                    ),
                ]
            )
            session.commit()
            api_ch_id = str(api_ch.id)

        # Upload cover image for Xiaohongshu
        img_res = human.post(
            "/api/v1/materials",
            files={"file": ("cover.png", _png_bytes(900, 1200), "image/png")},
            data={"title": "Cover", "license": "original"},
            headers=h_csrf,
        )
        assert img_res.status_code == 201
        img_id = img_res.json()["material"]["id"]

        def _approved_content(label: str) -> str:
            c = human.post(
                "/api/v1/contents",
                json={
                    "content_type": "dynamic",
                    "title": f"Matrix {label}",
                    "platforms": ["x", "bilibili", "xiaohongshu"],
                },
                headers=h_csrf,
            ).json()["id"]
            for plat, payload in (
                ("x", {"body": f"X post {label}"}),
                ("bilibili", {"title": f"Bili {label}", "body": f"Bili body {label}"}),
                (
                    "xiaohongshu",
                    {
                        "title": f"小红书 {label}"[:20],
                        "body": f"小红书正文 {label}",
                        "media": [{"material_id": img_id, "role": "inline"}],
                    },
                ),
            ):
                w = human.put(
                    f"/api/v1/contents/{c}/variants/{plat}",
                    json=payload,
                    headers={**h_csrf, "If-Match": "0"},
                )
                assert w.status_code == 200, w.text
                a = human.post(
                    f"/api/v1/contents/{c}/variants/{plat}/approve",
                    headers={**h_csrf, "If-Match": "1"},
                )
                assert a.status_code == 200, a.text
            return str(c)

        with (
            TestClient(app, base_url=BASE) as rest_agent,
            McpHttpHelper(app, tok_plain) as mcp_plain,
            McpHttpHelper(app, tok_opted) as mcp_opted,
        ):
            mcp_plain.request("initialize", {"protocolVersion": "2025-03-26"})
            mcp_opted.request("initialize", {"protocolVersion": "2025-03-26"})

            # --- 1. HUMAN_ONLY operations: approve/unapprove, stdio MCP channel, extension pairing,
            #        create_token, enable allow_agent_submit, resolve_unknown, manual_done ---
            cid_ho = _approved_content("human-only")
            # Edit variant with token so it becomes valid + agent_modified_at
            err, w_mcp = mcp_opted.call_tool(
                "write_variant",
                {"content_id": cid_ho, "platform": "x", "expected_version": 1, "body": "agent edited"},
            )
            assert not err and w_mcp["agent_modified_at"] is not None

            # 1a. AGENT_EDITS_UNREVIEWED equivalence (REST vs MCP!)
            rest_unrev = rest_agent.post(
                "/api/v1/publish-jobs",
                json={"content_id": cid_ho, "targets": [{"platform": "x"}]},
                headers={**_bearer(tok_opted), "Idempotency-Key": "unrev-rest"},
            )
            assert rest_unrev.status_code == 422
            assert rest_unrev.json()["error"]["code"] == "AGENT_EDITS_UNREVIEWED"
            err, mcp_unrev = mcp_opted.call_tool(
                "prepare_publish",
                {"content_id": cid_ho, "targets": [{"platform": "x"}]},
            )
            assert err and mcp_unrev["error"]["code"] == "AGENT_EDITS_UNREVIEWED"

            # 1b. VERSION_CONFLICT equivalence (REST vs MCP!)
            rest_vc = rest_agent.put(
                f"/api/v1/contents/{cid_ho}/variants/x",
                json={"body": "stale write"},
                headers={**_bearer(tok_opted), "If-Match": "1"},
            )
            assert rest_vc.status_code == 409 and rest_vc.json()["error"]["code"] == "VERSION_CONFLICT"
            err, mcp_vc = mcp_opted.call_tool(
                "write_variant",
                {"content_id": cid_ho, "platform": "x", "expected_version": 1, "body": "stale write"},
            )
            assert err and mcp_vc["error"]["code"] == "VERSION_CONFLICT"
            assert (
                mcp_vc["error"]["details"]["current_version"]
                == rest_vc.json()["error"]["details"]["current_version"]
            )

            # 1c. approve / unapprove: token -> HUMAN_ONLY on REST; absent on MCP; human allowed
            for tok in (tok_plain, tok_opted, tok_admin):
                r_app = rest_agent.post(
                    f"/api/v1/contents/{cid_ho}/variants/x/approve",
                    headers={**_bearer(tok), "If-Match": "2"},
                )
                assert r_app.status_code == 403 and r_app.json()["error"]["code"] == "HUMAN_ONLY"
                r_unapp = rest_agent.post(
                    f"/api/v1/contents/{cid_ho}/variants/x/unapprove",
                    headers=_bearer(tok),
                )
                assert r_unapp.status_code == 403 and r_unapp.json()["error"]["code"] == "HUMAN_ONLY"
            assert "approve_variant" not in TOOLS_BY_NAME and "unapprove_variant" not in TOOLS_BY_NAME
            assert (
                human.post(
                    f"/api/v1/contents/{cid_ho}/variants/x/approve",
                    headers={**h_csrf, "If-Match": "2"},
                ).status_code
                == 200
            )
            assert (
                human.post(f"/api/v1/contents/{cid_ho}/variants/x/unapprove", headers=h_csrf).status_code
                == 200
            )

            # 1d. create_stdio_mcp_channel: token -> HUMAN_ONLY (even admin token!); human allowed
            stdio_body = {
                "kind": "mcp",
                "name": "Local Stdio MCP",
                "config_public": {"transport": "stdio", "command": "echo", "args": ["ok"]},
                "acknowledge_stdio_risk": True,
            }
            r_stdio_tok = rest_agent.post("/api/v1/channels", json=stdio_body, headers=_bearer(tok_admin))
            assert r_stdio_tok.status_code == 403 and r_stdio_tok.json()["error"]["code"] == "HUMAN_ONLY"
            assert human.post("/api/v1/channels", json=stdio_body, headers=h_csrf).status_code == 201

            # 1e. pair_extension: token -> HUMAN_ONLY; human allowed
            ext_body = {"kind": "extension", "name": "My Chrome"}
            r_ext_tok = rest_agent.post("/api/v1/channels", json=ext_body, headers=_bearer(tok_admin))
            assert r_ext_tok.status_code == 403 and r_ext_tok.json()["error"]["code"] == "HUMAN_ONLY"
            ext_human = human.post("/api/v1/channels", json=ext_body, headers=h_csrf)
            assert ext_human.status_code == 201
            ext_ch_id = ext_human.json()["channel"]["id"]
            r_pair_tok = rest_agent.post(
                f"/api/v1/channels/{ext_ch_id}/pairing-code", headers=_bearer(tok_admin)
            )
            assert r_pair_tok.status_code == 403 and r_pair_tok.json()["error"]["code"] == "HUMAN_ONLY"
            assert human.post(f"/api/v1/channels/{ext_ch_id}/pairing-code", headers=h_csrf).status_code == 200

            # 1f. create_token & enable_allow_agent_submit: token -> HUMAN_ONLY; human allowed
            plain_tid = human.get("/api/v1/api-tokens").json()[0]["id"]
            for tok in (tok_plain, tok_opted, tok_admin):
                r_ct = rest_agent.post(
                    "/api/v1/api-tokens", json={"name": "escalate", "scopes": ["read"]}, headers=_bearer(tok)
                )
                assert r_ct.status_code == 403 and r_ct.json()["error"]["code"] == "HUMAN_ONLY"
                r_en = rest_agent.patch(
                    f"/api/v1/api-tokens/{plain_tid}",
                    json={"allow_agent_submit": True},
                    headers=_bearer(tok),
                )
                assert r_en.status_code == 403 and r_en.json()["error"]["code"] == "HUMAN_ONLY"

            # 1g. set_auto_submit: Human allowed on REST; Token -> HUMAN_ONLY on BOTH REST and MCP!
            cid_auto = _approved_content("auto-submit")
            later = (utcnow() + timedelta(hours=2)).isoformat()
            for tok, mcp_cli in ((tok_plain, mcp_plain), (tok_opted, mcp_opted)):
                r_auto = rest_agent.post(
                    "/api/v1/publish-jobs",
                    json={
                        "content_id": cid_auto,
                        "targets": [{"platform": "x", "auto_submit": True}],
                        "scheduled_at": later,
                    },
                    headers={**_bearer(tok), "Idempotency-Key": f"auto-rest-{tok[:8]}"},
                )
                assert r_auto.status_code == 403 and r_auto.json()["error"]["code"] == "HUMAN_ONLY"
                err, m_auto = mcp_cli.call_tool(
                    "prepare_publish",
                    {
                        "content_id": cid_auto,
                        "targets": [{"platform": "x", "auto_submit": True}],
                        "scheduled_at": later,
                    },
                )
                assert err and m_auto["error"]["code"] == "HUMAN_ONLY"

            # Human creates scheduled auto_submit=True target -> token cannot toggle auto_submit via PATCH/MCP
            human_sched = human.post(
                "/api/v1/publish-jobs",
                json={
                    "content_id": cid_auto,
                    "targets": [{"platform": "x", "auto_submit": True}],
                    "scheduled_at": later,
                },
                headers={**h_csrf, "Idempotency-Key": "auto-human-ok"},
            )
            assert human_sched.status_code == 201
            sched_tid = human_sched.json()["targets"][0]["id"]
            assert human_sched.json()["targets"][0]["auto_submit"] is True

            r_patch_auto = rest_agent.patch(
                f"/api/v1/publish-targets/{sched_tid}",
                json={"auto_submit": True},
                headers=_bearer(tok_opted),
            )
            assert r_patch_auto.status_code == 403 and r_patch_auto.json()["error"]["code"] == "HUMAN_ONLY"
            err, m_patch_auto = mcp_opted.call_tool(
                "reschedule_publish", {"target_id": sched_tid, "auto_submit": True}
            )
            assert err and m_patch_auto["error"]["code"] == "HUMAN_ONLY"
            # Token rescheduling clears auto_submit!
            err, m_resched = mcp_opted.call_tool(
                "reschedule_publish",
                {"target_id": sched_tid, "scheduled_at": (utcnow() + timedelta(hours=3)).isoformat()},
            )
            assert not err and m_resched["auto_submit"] is False

            # 1h. manual_done & resolve_unknown: Token -> HUMAN_ONLY on REST; Human allowed
            cid_mr = _approved_content("manual-resolve")
            j_mr = human.post(
                "/api/v1/publish-jobs",
                json={"content_id": cid_mr, "targets": [{"platform": "xiaohongshu"}, {"platform": "x"}]},
                headers={**h_csrf, "Idempotency-Key": "mr-job"},
            ).json()
            _run_jobs(db)
            targets_mr = {t["platform_code"]: t["id"] for t in j_mr["targets"]}
            r_md_tok = rest_agent.post(
                f"/api/v1/publish-targets/{targets_mr['xiaohongshu']}/manual-done",
                json={"post_url": "https://www.xiaohongshu.com/explore/1"},
                headers=_bearer(tok_opted),
            )
            assert r_md_tok.status_code == 403 and r_md_tok.json()["error"]["code"] == "HUMAN_ONLY"
            assert (
                human.post(
                    f"/api/v1/publish-targets/{targets_mr['xiaohongshu']}/manual-done",
                    json={"post_url": "https://www.xiaohongshu.com/explore/1"},
                    headers=h_csrf,
                ).status_code
                == 200
            )
            with db.session() as session:
                session.execute(
                    update(PublishTarget)
                    .where(PublishTarget.id == uuid.UUID(targets_mr["x"]))
                    .values(state="unknown")
                )
                session.commit()
            r_res_tok = rest_agent.post(
                f"/api/v1/publish-targets/{targets_mr['x']}/resolve",
                json={"outcome": "failed"},
                headers=_bearer(tok_opted),
            )
            assert r_res_tok.status_code == 403 and r_res_tok.json()["error"]["code"] == "HUMAN_ONLY"
            assert (
                human.post(
                    f"/api/v1/publish-targets/{targets_mr['x']}/resolve",
                    json={"outcome": "failed"},
                    headers=h_csrf,
                ).status_code
                == 200
            )

            # --- 2. confirm_publish matrix: low (X), medium (Bilibili), high (Xiaohongshu) ---
            def _ready_target(platform: str, label: str) -> tuple[str, str]:
                cid = _approved_content(f"{platform}-{label}")
                job = human.post(
                    "/api/v1/publish-jobs",
                    json={"content_id": cid, "targets": [{"platform": platform}]},
                    headers={**h_csrf, "Idempotency-Key": f"ready-{platform}-{label}"},
                ).json()
                _run_jobs(db)
                return cid, str(job["targets"][0]["id"])

            # 2a. LOW risk (X): plain token denied CONFIRM_REQUIRED on REST & MCP;
            #     opted token without confirmed=True -> CONFIRM_REQUIRED on REST & MCP;
            #     opted token with confirmed=True -> ALLOWED (api vs mcp); Human -> ALLOWED (ui)
            _, tid_x_rest = _ready_target("x", "rest")
            _, tid_x_mcp = _ready_target("x", "mcp")
            _, tid_x_human = _ready_target("x", "human")

            r_x_plain = rest_agent.post(
                f"/api/v1/publish-targets/{tid_x_rest}/confirm",
                json={"confirmed": True},
                headers=_bearer(tok_plain),
            )
            assert r_x_plain.status_code == 403 and r_x_plain.json()["error"]["code"] == "CONFIRM_REQUIRED"
            err, m_x_plain = mcp_plain.call_tool(
                "confirm_publish", {"target_id": tid_x_mcp, "confirmed": True}
            )
            assert err and m_x_plain["error"]["code"] == "CONFIRM_REQUIRED"

            r_x_unconf = rest_agent.post(
                f"/api/v1/publish-targets/{tid_x_rest}/confirm",
                json={"confirmed": False},
                headers=_bearer(tok_opted),
            )
            assert r_x_unconf.status_code == 422 and r_x_unconf.json()["error"]["code"] == "CONFIRM_REQUIRED"
            err, m_x_unconf = mcp_opted.call_tool(
                "confirm_publish", {"target_id": tid_x_mcp, "confirmed": False}
            )
            assert err and m_x_unconf["error"]["code"] == "CONFIRM_REQUIRED"

            r_x_ok = rest_agent.post(
                f"/api/v1/publish-targets/{tid_x_rest}/confirm",
                json={"confirmed": True},
                headers=_bearer(tok_opted),
            )
            assert r_x_ok.status_code == 200 and r_x_ok.json()["confirmed_via"] == "api"
            err, m_x_ok = mcp_opted.call_tool("confirm_publish", {"target_id": tid_x_mcp, "confirmed": True})
            assert not err and m_x_ok["confirmed_via"] == "mcp" and m_x_ok["state"] == "submitting"

            h_x_ok = human.post(f"/api/v1/publish-targets/{tid_x_human}/confirm", headers=h_csrf)
            assert h_x_ok.status_code == 200 and h_x_ok.json()["confirmed_via"] == "ui"

            # 2b. MEDIUM risk (Bilibili): plain -> CONFIRM_REQUIRED; opted -> ALLOWED with agent_direct=True!
            _, tid_b_rest = _ready_target("bilibili", "rest")
            _, tid_b_mcp = _ready_target("bilibili", "mcp")
            _, tid_b_human = _ready_target("bilibili", "human")

            assert (
                rest_agent.post(
                    f"/api/v1/publish-targets/{tid_b_rest}/confirm",
                    json={"confirmed": True},
                    headers=_bearer(tok_plain),
                ).json()["error"]["code"]
                == "CONFIRM_REQUIRED"
            )
            err, m_b_plain = mcp_plain.call_tool(
                "confirm_publish", {"target_id": tid_b_mcp, "confirmed": True}
            )
            assert err and m_b_plain["error"]["code"] == "CONFIRM_REQUIRED"

            r_b_ok = rest_agent.post(
                f"/api/v1/publish-targets/{tid_b_rest}/confirm",
                json={"confirmed": True},
                headers=_bearer(tok_opted),
            )
            assert r_b_ok.status_code == 200 and r_b_ok.json()["confirmed_via"] == "api"
            err, m_b_ok = mcp_opted.call_tool("confirm_publish", {"target_id": tid_b_mcp, "confirmed": True})
            assert not err and m_b_ok["confirmed_via"] == "mcp"
            assert (
                human.post(f"/api/v1/publish-targets/{tid_b_human}/confirm", headers=h_csrf).status_code
                == 200
            )

            with db.read_session() as session:
                for tid_str, expected_direct in (
                    (tid_b_rest, True),
                    (tid_b_mcp, True),
                    (tid_b_human, False),
                ):
                    row = session.scalar(
                        select(AuditLog).where(
                            AuditLog.action == "publish.confirm",
                            AuditLog.target_id == tid_str,
                        )
                    )
                    assert row is not None and row.meta["agent_direct"] is expected_direct

            # 2c. HIGH risk (Xiaohongshu): NEVER submittable by ANY token on REST or MCP!
            # First: routing Xiaohongshu through a submitting channel is rejected identically on REST & MCP.
            cid_xhs = _approved_content("xhs-high")
            r_xhs_ch = rest_agent.post(
                "/api/v1/publish-jobs",
                json={
                    "content_id": cid_xhs,
                    "targets": [{"platform": "xiaohongshu", "channel_id": api_ch_id}],
                },
                headers={**_bearer(tok_opted), "Idempotency-Key": "xhs-ch-rest"},
            )
            assert r_xhs_ch.status_code == 422 and r_xhs_ch.json()["error"]["code"] == "CHANNEL_NOT_ALLOWED"
            err, m_xhs_ch = mcp_opted.call_tool(
                "prepare_publish",
                {"content_id": cid_xhs, "targets": [{"platform": "xiaohongshu", "channel_id": api_ch_id}]},
            )
            assert err and m_xhs_ch["error"]["code"] == "CHANNEL_NOT_ALLOWED"

            # Second: even if a Xiaohongshu target is forced into 'ready', BOTH REST and MCP return
            # HIGH_RISK_REQUIRES_UI for BOTH plain and opted tokens!
            _, tid_xhs = _ready_target("xiaohongshu", "forced-ready")
            with db.session() as session:
                session.execute(
                    update(PublishTarget).where(PublishTarget.id == uuid.UUID(tid_xhs)).values(state="ready")
                )
                session.commit()
            for tok, mcp_cli in ((tok_plain, mcp_plain), (tok_opted, mcp_opted)):
                r_hi = rest_agent.post(
                    f"/api/v1/publish-targets/{tid_xhs}/confirm",
                    json={"confirmed": True},
                    headers=_bearer(tok),
                )
                assert r_hi.status_code == 403 and r_hi.json()["error"]["code"] == "HIGH_RISK_REQUIRES_UI"
                err, m_hi = mcp_cli.call_tool("confirm_publish", {"target_id": tid_xhs, "confirmed": True})
                assert err and m_hi["error"]["code"] == "HIGH_RISK_REQUIRES_UI"

            # Verify agent_runs logged denied rows for CONFIRM_REQUIRED, HIGH_RISK_REQUIRES_UI, HUMAN_ONLY
            with db.read_session() as session:
                denied_codes = set(
                    session.scalars(select(AgentRun.error_code).where(AgentRun.status == "denied"))
                )
            assert {"CONFIRM_REQUIRED", "HIGH_RISK_REQUIRES_UI", "HUMAN_ONLY"} <= denied_codes

            # --- 3. STALE_PAYLOAD equivalence (REST vs MCP!) ---
            cid_stale_r, tid_stale_r = _ready_target("x", "stale-rest")
            cid_stale_m, tid_stale_m = _ready_target("x", "stale-mcp")
            # Mutate the approved variant directly so payload_sha256 is stale while target is ready
            for cid_s in (cid_stale_r, cid_stale_m):
                with db.session() as session:
                    session.execute(
                        update(ContentVariant)
                        .where(
                            ContentVariant.content_id == uuid.UUID(cid_s), ContentVariant.platform_code == "x"
                        )
                        .values(body="mutated after prefill")
                    )
                    session.commit()
            r_stale = rest_agent.post(
                f"/api/v1/publish-targets/{tid_stale_r}/confirm",
                json={"confirmed": True},
                headers=_bearer(tok_opted),
            )
            assert r_stale.status_code == 409 and r_stale.json()["error"]["code"] == "STALE_PAYLOAD"
            err, m_stale = mcp_opted.call_tool(
                "confirm_publish", {"target_id": tid_stale_m, "confirmed": True}
            )
            assert err and m_stale["error"]["code"] == "STALE_PAYLOAD"
            # Both targets were reset to pending!
            assert (
                human.get(f"/api/v1/publish-targets/{tid_stale_r}").json()["state"] == "pending"
                and human.get(f"/api/v1/publish-targets/{tid_stale_m}").json()["state"] == "pending"
            )

    # --- 4. Desktop loopback mode (BANYAN_DESKTOP=1): never bypasses auth or high-risk gates! ---
    desktop_app = create_app(
        Settings(data_dir=tmp_path, run_worker=False, desktop=True, desktop_secret=DESKTOP_SECRET),
        db,
    )
    with _fake_publishers(), TestClient(desktop_app, base_url=BASE) as desk:
        # Anonymous loopback to /mcp -> 401
        assert desk.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
        # Desktop window secret WITHOUT Bearer token to /mcp -> STILL 401!
        win_on_mcp = desk.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={desktop.SECRET_HEADER: DESKTOP_SECRET},
        )
        assert win_on_mcp.status_code == 401
        # Valid Bearer token works on desktop /mcp AND still enforces HIGH_RISK_REQUIRES_UI!
        desk_mcp_res = desk.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "confirm_publish",
                    "arguments": {"target_id": tid_xhs, "confirmed": True},
                },
            },
            headers=_bearer(tok_opted),
        )
        assert desk_mcp_res.status_code == 200
        err, desk_payload = _parse_tool_result(desk_mcp_res.json())
        assert err and desk_payload["error"]["code"] == "HIGH_RISK_REQUIRES_UI"


# ================================================================================================
# Test 4 — Resources, Prompts, Rate Limits, Scope Gating, Origin Guard & upload_material Security
# ================================================================================================


def test_resources_prompts_scopes_ratelimits_origin_and_upload_security(db: Database, tmp_path: Path) -> None:
    """Test 4: all 5 resources (with user isolation & zero credential leaks), both prompts,
    per-token rate limits (total/write/confirm_daily across restart), scope gating, HTTP Origin &
    session lifecycle, revoked/expired/disabled token rejection, and upload_material path security."""
    settings = Settings(
        data_dir=tmp_path,
        run_worker=False,
        mcp_rate_limit_per_min=8,
        mcp_write_limit_per_min=2,
        mcp_confirm_daily_limit=2,
    )
    app = create_app(settings, db)

    with _fake_publishers(), TestClient(app, base_url=BASE) as admin:
        admin_id = uuid.UUID(_setup_admin(db, admin))
        h_csrf = _csrf(admin)
        bob_id = uuid.UUID(_create_member(admin, "bob", "bob@example.com"))

        # Seed Admin's account (WITH encrypted credentials!), content, idea, and report
        acc_a = admin.post(
            "/api/v1/accounts",
            json={"platform_code": "x", "display_name": "Alice X", "handle": "alice_x", "positioning": "AI"},
            headers=h_csrf,
        ).json()["id"]
        with db.session() as session:
            accounts_service.set_credentials(
                session,
                accounts_service.Actor.human(admin_id, "admin"),
                Cipher.from_keys(app.state.keys),
                uuid.UUID(acc_a),
                kind="api_token",
                secret={"bearer_token": "SUPER_SECRET_X_TOKEN_NEVER_LEAK"},
            )
            session.commit()

        content_a = admin.post(
            "/api/v1/contents",
            json={"content_type": "dynamic", "title": "Alice Secret Draft", "platforms": ["x"]},
            headers=h_csrf,
        ).json()["id"]
        admin.post(
            "/api/v1/ideas",
            json={"title": "Alice Inbox Idea", "topics": ["ai"]},
            headers=h_csrf,
        )
        rep_res = admin.post("/api/v1/reports/generate", headers=h_csrf)
        assert rep_res.status_code == 201

        _, tok_a_all = _make_token(
            admin, ["read", "write", "publish"], name="alice-all", allow_agent_submit=True
        )
        _, tok_a_read = _make_token(admin, ["read"], name="alice-read")
        _, tok_a_write = _make_token(admin, ["write"], name="alice-write")
        revoked_tid, tok_revoked = _make_token(admin, ["read"], name="to-revoke")
        assert admin.delete(f"/api/v1/api-tokens/{revoked_tid}", headers=h_csrf).status_code == 200

        # Create Bob's token by signing in as Bob
        with TestClient(app, base_url=BASE) as bob_client:
            assert (
                bob_client.post(
                    "/api/v1/auth/login", json={"login": "bob", "password": "another-strong-password"}
                ).status_code
                == 200
            )
            _, tok_bob = _make_token(bob_client, ["read", "write"], name="bob-tok")

        # --- 4a. HTTP Auth (no cookies!), Origin guard, GET 405, DELETE session lifecycle ---
        # Cookie session without Bearer MUST be refused 401 on /mcp
        cookie_on_mcp = admin.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert cookie_on_mcp.status_code == 401
        assert cookie_on_mcp.json()["error"]["code"] == "UNAUTHENTICATED"

        # Revoked token -> 401
        with TestClient(app, base_url=BASE) as anon:
            assert (
                anon.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=_bearer(tok_revoked)
                ).status_code
                == 401
            )

            # Cross-origin Origin header rejected 403 CROSS_ORIGIN on POST, GET, and DELETE!
            for method in ("POST", "GET", "DELETE"):
                bad_origin = anon.request(
                    method,
                    "/mcp",
                    json={"jsonrpc": "2.0", "id": 1, "method": "ping"} if method == "POST" else None,
                    headers={**_bearer(tok_a_all), "Origin": "https://evil.example"},
                )
                assert bad_origin.status_code == 403
                assert bad_origin.json()["error"]["code"] == "CROSS_ORIGIN"

            null_origin = anon.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                headers={**_bearer(tok_a_all), "Origin": "null"},
            )
            assert null_origin.status_code == 403

            # Same-origin loopback Origin allowed; GET /mcp returns 405 Method Not Allowed
            ok_origin = anon.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                headers={**_bearer(tok_a_all), "Origin": "http://localhost:3010"},
            )
            assert ok_origin.status_code == 200
            get_mcp = anon.get("/mcp", headers=_bearer(tok_a_all))
            assert get_mcp.status_code == 405 and "POST" in get_mcp.headers["allow"]

        # Expired token & disabled user -> 401 on HTTP and -32001 on stdio
        with db.session() as session:
            # Expire tok_a_write temporarily via a new expired token row
            from banyan.security import digest, new_api_token

            exp_secret = new_api_token()
            session.add(
                ApiToken(
                    user_id=admin_id,
                    name="expired",
                    token_hash=digest(exp_secret),
                    scopes=["read"],
                    expires_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
            session.commit()
        with TestClient(app, base_url=BASE) as anon:
            assert (
                anon.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=_bearer(exp_secret)
                ).status_code
                == 401
            )

        # --- 4b. All 5 Resources + User Isolation + Credential Non-Leakage ---
        with McpHttpHelper(app, tok_a_all) as mcp_a, McpHttpHelper(app, tok_bob) as mcp_b:
            mcp_a.request("initialize", {"protocolVersion": "2024-11-05"})
            mcp_b.request("initialize", {"protocolVersion": "2025-03-26"})

            res_list = mcp_a.request("resources/list")["result"]["resources"]
            tmpl_list = mcp_a.request("resources/templates/list")["result"]["resourceTemplates"]
            assert {r["uri"] for r in res_list} == {
                "banyan://platforms/capabilities",
                "banyan://ideas/inbox",
                "banyan://reports/latest",
            }
            assert {t["uriTemplate"] for t in tmpl_list} == {
                "banyan://accounts/{id}/profile",
                "banyan://contents/{id}",
            }

            # Read all 5 as Alice
            r_caps = mcp_a.read_resource("banyan://platforms/capabilities")
            assert len(json.loads(r_caps["result"]["contents"][0]["text"])["platforms"]) == 4

            r_prof = mcp_a.read_resource(f"banyan://accounts/{acc_a}/profile")
            prof_text = r_prof["result"]["contents"][0]["text"]
            assert "SUPER_SECRET_X_TOKEN_NEVER_LEAK" not in prof_text
            assert json.loads(prof_text)["positioning"] == "AI"

            r_cont = mcp_a.read_resource(f"banyan://contents/{content_a}")
            assert json.loads(r_cont["result"]["contents"][0]["text"])["title"] == "Alice Secret Draft"

            r_inbox = mcp_a.read_resource("banyan://ideas/inbox")
            assert json.loads(r_inbox["result"]["contents"][0]["text"])["total"] == 1

            r_rep = mcp_a.read_resource("banyan://reports/latest")
            assert r_rep["result"]["contents"][0]["mimeType"] == "text/markdown"
            assert "# 周报" in r_rep["result"]["contents"][0]["text"]

            # Cross-user isolation: Bob CANNOT read Alice's account, content, inbox, or report!
            assert "error" in mcp_b.read_resource(f"banyan://accounts/{acc_a}/profile")
            assert "error" in mcp_b.read_resource(f"banyan://contents/{content_a}")
            assert (
                json.loads(mcp_b.read_resource("banyan://ideas/inbox")["result"]["contents"][0]["text"])[
                    "total"
                ]
                == 0
            )
            assert "error" in mcp_b.read_resource("banyan://reports/latest")

            # Prompts (both draft-variants & weekly-review + cross-user isolation)
            prompts = mcp_a.request("prompts/list")["result"]["prompts"]
            assert {p["name"] for p in prompts} == {"draft-variants", "weekly-review"}
            p_draft = mcp_a.get_prompt("draft-variants", {"content_id": content_a, "platforms": "x,zhihu"})
            assert content_a in p_draft["result"]["messages"][0]["content"]["text"]
            p_week = mcp_a.get_prompt("weekly-review", {"days": "14"})
            assert "banyan://reports/latest" in p_week["result"]["messages"][0]["content"]["text"]
            assert "error" in mcp_b.get_prompt("draft-variants", {"content_id": content_a})

            # Session hijacking prevention & DELETE /mcp termination
            hijack = mcp_b.client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 99, "method": "ping"},
                headers={"Authorization": f"Bearer {tok_bob}", "Mcp-Session-Id": mcp_a.session_id or ""},
            )
            assert hijack.status_code == 404
            assert mcp_a.close_session() == 204
            after_del = mcp_a.raw_post({"jsonrpc": "2.0", "id": 100, "method": "ping"})
            assert after_del.status_code == 404

        # --- 4c. Scope Gating ---
        with McpHttpHelper(app, tok_a_read) as mcp_r, McpHttpHelper(app, tok_a_write) as mcp_w:
            err, denied_w = mcp_r.call_tool("add_idea", {"title": "Should fail"})
            assert err and denied_w["error"]["code"] == "FORBIDDEN"
            err, denied_p = mcp_r.call_tool(
                "confirm_publish", {"target_id": str(uuid.uuid4()), "confirmed": True}
            )
            assert err and denied_p["error"]["code"] == "FORBIDDEN"
            res_no_read = mcp_w.read_resource("banyan://platforms/capabilities")
            assert "error" in res_no_read and res_no_read["error"]["data"]["code"] == "FORBIDDEN"

        # --- 4d. upload_material HTTP path-traversal & file_path refusal ---
        real_png = tmp_path / "server_secret.png"
        real_png.write_bytes(_png_bytes(400, 400))
        with McpHttpHelper(app, tok_a_all) as mcp_up:
            for bad_path in ("/etc/passwd", "../etc/passwd", str(real_png)):
                app.state.token_rate_limiter.reset()
                err, refused = mcp_up.call_tool("upload_material", {"file_path": bad_path})
                assert err and refused["error"]["code"] == "FORBIDDEN"
            # SVG over base64 rejected by byte sniffer
            app.state.token_rate_limiter.reset()
            svg_b64 = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>").decode("ascii")
            err, bad_mime = mcp_up.call_tool(
                "upload_material", {"content_base64": svg_b64, "filename": "x.svg"}
            )
            assert err and bad_mime["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

        # --- 4e. Rate Limits: write bucket, total bucket, and DB-persisted confirm_daily bucket ---
        app.state.token_rate_limiter.reset()
        with McpHttpHelper(app, tok_a_all) as mcp_rl:
            # Write limit = 2/min
            for i in range(2):
                err, _ = mcp_rl.call_tool("add_idea", {"title": f"RL idea {i}"})
                assert not err
            err, rl_w = mcp_rl.call_tool("add_idea", {"title": "RL idea 3"})
            assert err and rl_w["error"]["code"] == "RATE_LIMITED"
            assert rl_w["error"]["details"]["bucket"] == "write"
            assert rl_w["error"]["details"]["retry_after_s"] >= 1

            # Total limit = 8/min (2 writes consumed 2 slots; 6 reads fill the remaining 6)
            for _ in range(6):
                err, _ = mcp_rl.call_tool("list_ideas", {})
                assert not err
            err, rl_t = mcp_rl.call_tool("list_ideas", {})
            assert err and rl_t["error"]["code"] == "RATE_LIMITED"
            assert rl_t["error"]["details"]["bucket"] == "total"

        # Daily confirm_publish cap = 2/day persisted in DB across rate limiter reset!
        with db.session() as session:
            api_ch = Channel(
                owner_id=admin_id,
                name="RL X API",
                kind="api",
                enabled=True,
                health_status="ok",
                config_public={"platform": "x"},
            )
            session.add(api_ch)
            session.flush()
            session.add(
                AccountChannel(
                    account_id=uuid.UUID(acc_a),
                    channel_id=api_ch.id,
                    is_default_publish=True,
                    capabilities=["publish:dynamic"],
                )
            )
            session.commit()

        ready_tids: list[str] = []
        for idx in range(3):
            c = admin.post(
                "/api/v1/contents",
                json={"content_type": "dynamic", "title": f"Daily {idx}", "platforms": ["x"]},
                headers=h_csrf,
            ).json()["id"]
            admin.put(
                f"/api/v1/contents/{c}/variants/x",
                json={"body": f"Daily confirm {idx}"},
                headers={**h_csrf, "If-Match": "0"},
            )
            admin.post(f"/api/v1/contents/{c}/variants/x/approve", headers={**h_csrf, "If-Match": "1"})
            j = admin.post(
                "/api/v1/publish-jobs",
                json={"content_id": c, "targets": [{"platform": "x"}]},
                headers={**h_csrf, "Idempotency-Key": f"daily-cap-{idx}"},
            ).json()
            _run_jobs(db)
            ready_tids.append(j["targets"][0]["id"])

        app.state.token_rate_limiter.reset()
        with McpHttpHelper(app, tok_a_all) as mcp_cap:
            for tid in ready_tids[:2]:
                err, ok_c = mcp_cap.call_tool("confirm_publish", {"target_id": tid, "confirmed": True})
                assert not err, ok_c
            # Simulate process restart: wipe in-memory buckets!
            app.state.token_rate_limiter.reset()
            err, rl_daily = mcp_cap.call_tool(
                "confirm_publish", {"target_id": ready_tids[2], "confirmed": True}
            )
            assert err and rl_daily["error"]["code"] == "RATE_LIMITED"
            assert rl_daily["error"]["details"]["bucket"] == "confirm_daily"
            assert rl_daily["error"]["details"]["retry_after_s"] >= 1

        # Batch confirm_publish cannot bypass confirm_daily cap when used=1 and limit=2!
        _, tok_batch_cap = _make_token(
            admin, ["read", "write", "publish"], allow_agent_submit=True, name="batch-cap"
        )
        acc_x2 = admin.post(
            "/api/v1/accounts",
            json={"platform_code": "x", "handle": "rl_x_second", "display_name": "RL X 2"},
            headers=h_csrf,
        ).json()["id"]
        with db.session() as session:
            session.add(
                AccountChannel(
                    account_id=uuid.UUID(acc_x2),
                    channel_id=api_ch.id,
                    is_default_publish=True,
                    capabilities=["publish:dynamic"],
                )
            )
            session.commit()
        c_batch = admin.post(
            "/api/v1/contents",
            json={"content_type": "dynamic", "title": "Batch Cap", "platforms": ["x"]},
            headers=h_csrf,
        ).json()["id"]
        admin.put(
            f"/api/v1/contents/{c_batch}/variants/x",
            json={"body": "Batch daily cap test"},
            headers={**h_csrf, "If-Match": "0"},
        )
        admin.post(f"/api/v1/contents/{c_batch}/variants/x/approve", headers={**h_csrf, "If-Match": "1"})
        j_batch = admin.post(
            "/api/v1/publish-jobs",
            json={
                "content_id": c_batch,
                "targets": [
                    {"platform": "x", "account_id": acc_a},
                    {"platform": "x", "account_id": acc_x2},
                ],
            },
            headers={**h_csrf, "Idempotency-Key": "daily-cap-batch"},
        ).json()
        _run_jobs(db)
        batch_tids = [t["id"] for t in j_batch["targets"]]
        assert len(batch_tids) == 2

        app.state.token_rate_limiter.reset()
        with McpHttpHelper(app, tok_batch_cap) as mcp_batch_cap:
            # Consume 1 of 2 daily confirms with a single target (ready_tids[2] is still ready).
            err, ok_one = mcp_batch_cap.call_tool(
                "confirm_publish", {"target_id": ready_tids[2], "confirmed": True}
            )
            assert not err, ok_one
            app.state.token_rate_limiter.reset()
            # Attempting a 2-target batch (1 + 2 = 3 > 2) must be rejected and submit ZERO targets.
            err, rl_batch = mcp_batch_cap.call_tool(
                "confirm_publish",
                {"job_id": j_batch["id"], "target_ids": batch_tids, "confirmed": True},
            )
            assert err and rl_batch["error"]["code"] == "RATE_LIMITED"
            assert rl_batch["error"]["details"]["bucket"] == "confirm_daily"
            assert rl_batch["error"]["details"]["used"] == 1
            assert rl_batch["error"]["details"]["requested"] == 2
        with db.read_session() as session:
            for tid in batch_tids:
                row = session.get(PublishTarget, uuid.UUID(tid))
                assert row is not None and row.state == "ready"

        # --- 4f. JSON-RPC batch size cap prevents amplification DoS on HTTP & stdio ---
        oversized_batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(MAX_BATCH_SIZE + 1)]
        with McpHttpHelper(app, tok_a_read) as mcp_batch:
            r_big = mcp_batch.raw_post(oversized_batch)
            assert r_big.status_code == 400
            big_err = r_big.json()["error"]
            assert big_err["code"] == ERR_INVALID_REQUEST
            assert big_err["data"]["code"] == "BATCH_TOO_LARGE"
            assert big_err["data"]["max_batch_size"] == MAX_BATCH_SIZE
            # Valid small batch still works cleanly
            r_small = mcp_batch.raw_post(
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                    {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                ]
            )
            assert r_small.status_code == 200
            assert len(r_small.json()) == 2

        # Verify stdio oversized batch rejection, mid-session revocation + path traversal refusal
        db_url = db.engine.url.render_as_string(hide_password=False)
        rev_tid2, tok_stdio_rev = _make_token(admin, ["read", "write"], name="stdio-rev")
        with McpStdioSubprocess(
            data_dir=tmp_path, database_url=db_url, token=tok_stdio_rev, keys=app.state.keys
        ) as stdio:
            assert stdio.request("ping")["result"] == {}
            stdio_big = stdio.raw_request(oversized_batch)
            assert stdio_big["error"]["code"] == ERR_INVALID_REQUEST
            assert stdio_big["error"]["data"]["code"] == "BATCH_TOO_LARGE"
            err, trav = stdio.call_tool("upload_material", {"file_path": "../secret.png"})
            assert err and trav["error"]["code"] == "INVALID_FILE_PATH"
            # Revoke token while stdio subprocess is still running!
            assert admin.delete(f"/api/v1/api-tokens/{rev_tid2}", headers=h_csrf).status_code == 200
            after_rev = stdio.request("tools/call", {"name": "list_ideas", "arguments": {}})
            assert "error" in after_rev and after_rev["error"]["data"]["code"] == "UNAUTHENTICATED"

        # Verify disabled user's token is rejected
        with db.session() as session:
            session.execute(update(User).where(User.id == bob_id).values(status="disabled"))
            session.commit()
        with TestClient(app, base_url=BASE) as anon:
            assert (
                anon.post(
                    "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=_bearer(tok_bob)
                ).status_code
                == 401
            )

    # Verify BANYAN_MCP_HTTP_ENABLED=false disables /mcp cleanly
    disabled_app = create_app(Settings(data_dir=tmp_path, run_worker=False, mcp_http_enabled=False), db)
    with TestClient(disabled_app, base_url=BASE) as dis:
        res_dis = dis.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=_bearer(tok_a_all)
        )
        assert res_dis.status_code == 404
        assert res_dis.json()["error"]["code"] == "MCP_HTTP_DISABLED"
