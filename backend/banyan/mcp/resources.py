"""All 5 Banyan MCP resources and resource templates (docs/08 §3.3).

Every resource requires the ``read`` scope and enforces ``owned()`` user isolation.
Account profiles never load or expose encrypted credentials.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

from ..actors import Actor
from ..db.base import Database
from ..errors import ApiError, not_found
from ..platforms.registry import PLATFORMS
from ..routes import contents as contents_route
from ..schemas.common import Page
from ..schemas.ideas import IdeaOut
from ..schemas.platforms import PlatformOut
from ..services import accounts, contents, ideas, reports
from .protocol import to_json_text

URI_CAPABILITIES = "banyan://platforms/capabilities"
URI_IDEAS_INBOX = "banyan://ideas/inbox"
URI_REPORTS_LATEST = "banyan://reports/latest"
TEMPLATE_ACCOUNT_PROFILE = "banyan://accounts/{id}/profile"
TEMPLATE_CONTENT = "banyan://contents/{id}"

_ACCOUNT_PROFILE_RE = re.compile(r"^banyan://accounts/([^/]+)/profile$")
_CONTENT_RE = re.compile(r"^banyan://contents/([^/]+)$")


STATIC_RESOURCES: tuple[dict[str, Any], ...] = (
    {
        "uri": URI_CAPABILITIES,
        "name": "Platform Capabilities",
        "description": (
            "[scope: read] Platform capability registry: character limits, counters, media rules, "
            "tag syntax, and risk levels for all supported platforms."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": URI_IDEAS_INBOX,
        "name": "Ideas Inbox",
        "description": "[scope: read] Owned candidate ideas currently in 'inbox' awaiting triage.",
        "mimeType": "application/json",
    },
    {
        "uri": URI_REPORTS_LATEST,
        "name": "Latest Weekly Report",
        "description": "[scope: read] Most recent generated weekly analytics report in Markdown.",
        "mimeType": "text/markdown",
    },
)

RESOURCE_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "uriTemplate": TEMPLATE_ACCOUNT_PROFILE,
        "name": "Account Profile",
        "description": (
            "[scope: read] Owned account profile (positioning, cadence, notes, status — no credentials)."
        ),
        "mimeType": "application/json",
    },
    {
        "uriTemplate": TEMPLATE_CONTENT,
        "name": "Content Draft & Variants",
        "description": (
            "[scope: read] Owned master content draft and all platform variants "
            "with optimistic-lock versions."
        ),
        "mimeType": "application/json",
    },
)


def _parse_uuid(raw: str, *, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as error:
        raise not_found(what) from error


async def read_resource(db: Database, actor: Actor, uri: str) -> dict[str, Any]:
    """Read one ``banyan://`` resource URI, enforcing ownership and returning MCP ``contents[]``."""
    clean_uri = uri.strip()

    if clean_uri == URI_CAPABILITIES:
        payload = {"platforms": [PlatformOut.of(p).model_dump(mode="json") for p in PLATFORMS.values()]}
        return {
            "contents": [
                {
                    "uri": URI_CAPABILITIES,
                    "mimeType": "application/json",
                    "text": to_json_text(payload),
                }
            ]
        }

    if clean_uri == URI_IDEAS_INBOX:

        def _read_inbox() -> dict[str, Any]:
            with db.read_session() as session:
                rows, total = ideas.list_ideas(
                    session, actor, ideas.IdeaFilter(status="inbox", limit=100, offset=0)
                )
                return Page[IdeaOut](items=[IdeaOut.model_validate(r) for r in rows], total=total).model_dump(
                    mode="json"
                )

        data = await asyncio.to_thread(_read_inbox)
        return {
            "contents": [
                {
                    "uri": URI_IDEAS_INBOX,
                    "mimeType": "application/json",
                    "text": to_json_text(data),
                }
            ]
        }

    if clean_uri == URI_REPORTS_LATEST:

        def _read_latest_report() -> str:
            with db.read_session() as session:
                rows, _ = reports.list_reports(session, actor, limit=1, offset=0)
                if not rows:
                    raise not_found("Report")
                return rows[0].body_md

        markdown = await asyncio.to_thread(_read_latest_report)
        return {
            "contents": [
                {
                    "uri": URI_REPORTS_LATEST,
                    "mimeType": "text/markdown",
                    "text": markdown,
                }
            ]
        }

    account_match = _ACCOUNT_PROFILE_RE.match(clean_uri)
    if account_match is not None:
        account_id = _parse_uuid(account_match.group(1), what="Account")

        def _read_profile() -> dict[str, Any]:
            with db.read_session() as session:
                acc = accounts.get_account(session, actor, account_id)
                return {
                    "id": str(acc.id),
                    "platform_code": acc.platform_code,
                    "handle": acc.handle,
                    "display_name": acc.display_name,
                    "avatar_url": acc.avatar_url,
                    "profile_url": acc.profile_url,
                    "status": acc.status,
                    "positioning": acc.positioning,
                    "cadence": acc.cadence,
                    "notes": acc.notes,
                    "is_default": acc.is_default,
                    "last_verified_at": acc.last_verified_at.isoformat() if acc.last_verified_at else None,
                }

        profile = await asyncio.to_thread(_read_profile)
        return {
            "contents": [
                {
                    "uri": clean_uri,
                    "mimeType": "application/json",
                    "text": to_json_text(profile),
                }
            ]
        }

    content_match = _CONTENT_RE.match(clean_uri)
    if content_match is not None:
        content_id = _parse_uuid(content_match.group(1), what="Content")

        def _read_content() -> dict[str, Any]:
            with db.read_session() as session:
                content = contents.get_content(session, actor, content_id)
                return contents_route.content_out(content).model_dump(mode="json")

        content_data = await asyncio.to_thread(_read_content)
        return {
            "contents": [
                {
                    "uri": clean_uri,
                    "mimeType": "application/json",
                    "text": to_json_text(content_data),
                }
            ]
        }

    raise ApiError(404, "NOT_FOUND", f"Unknown resource URI: {clean_uri}")
