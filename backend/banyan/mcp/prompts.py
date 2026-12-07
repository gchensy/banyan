"""All 2 Banyan MCP prompts (docs/08 §3.4): ``draft-variants`` and ``weekly-review``."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from ..actors import Actor
from ..db.base import Database
from ..errors import ApiError, not_found
from ..platforms.registry import PLATFORMS, get_platform
from ..services import contents

PROMPT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "draft-variants",
        "description": (
            "[scope: read] Given content_id and optional platforms, read platform capabilities first, "
            "then draft and validate a tailored variant for each requested platform."
        ),
        "arguments": [
            {
                "name": "content_id",
                "description": "UUID of the master content draft to adapt.",
                "required": True,
            },
            {
                "name": "platforms",
                "description": (
                    "Optional comma-separated platform codes (e.g. 'xiaohongshu,x,bilibili,zhihu'). "
                    "Defaults to existing variants on the content or all supported platforms."
                ),
                "required": False,
            },
        ],
    },
    {
        "name": "weekly-review",
        "description": (
            "[scope: read] Read the latest weekly report together with Top/Bottom performers and "
            "history analytics, then produce actionable weekly review takeaways and next-cycle ideas."
        ),
        "arguments": [
            {
                "name": "report_id",
                "description": "Optional specific report UUID (defaults to banyan://reports/latest).",
                "required": False,
            },
            {
                "name": "days",
                "description": "Optional lookback window in days for supporting analytics (default '30').",
                "required": False,
            },
        ],
    },
)

PROMPT_NAMES: frozenset[str] = frozenset(p["name"] for p in PROMPT_SPECS)


async def get_prompt(
    db: Database,
    actor: Actor,
    name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    args = arguments or {}

    if name == "draft-variants":
        raw_cid = args.get("content_id")
        if not isinstance(raw_cid, str) or not raw_cid.strip():
            raise ApiError(422, "INVALID_REQUEST", "draft-variants requires a 'content_id' argument")
        try:
            content_id = uuid.UUID(raw_cid.strip())
        except ValueError as error:
            raise ApiError(422, "INVALID_REQUEST", "content_id must be a valid UUID") from error

        raw_platforms = args.get("platforms")
        requested_platforms: list[str] = []
        if isinstance(raw_platforms, str) and raw_platforms.strip():
            for part in raw_platforms.split(","):
                code = part.strip()
                if code:
                    if get_platform(code) is None:
                        raise ApiError(
                            422, "UNKNOWN_PLATFORM", f"Unknown platform '{code}'", {"platform": code}
                        )
                    if code not in requested_platforms:
                        requested_platforms.append(code)
        elif isinstance(raw_platforms, list):
            for item in raw_platforms:
                if isinstance(item, str) and item.strip():
                    code = item.strip()
                    if get_platform(code) is None:
                        raise ApiError(
                            422, "UNKNOWN_PLATFORM", f"Unknown platform '{code}'", {"platform": code}
                        )
                    if code not in requested_platforms:
                        requested_platforms.append(code)

        def _load_content() -> tuple[str, str, dict[str, int]]:
            with db.read_session() as session:
                content = contents.get_content(session, actor, content_id)
                versions = {v.platform_code: v.version for v in content.variants}
                return content.title or "(untitled)", content.content_type, versions

        title, content_type, versions = await asyncio.to_thread(_load_content)
        target_platforms = requested_platforms or sorted(versions) or list(PLATFORMS.keys())
        version_hint = ", ".join(f"{p} (expected_version={versions.get(p, 0)})" for p in target_platforms)
        prompt_text = (
            f"Draft and validate platform variants for Banyan content `{content_id}` "
            f"(title: {title!r}, content_type: `{content_type}`).\n\n"
            f"Target platforms: {version_hint}.\n\n"
            "Follow this exact sequence:\n"
            "1. Read `banyan://platforms/capabilities` (or call `get_platform_capabilities`) first. "
            "Never guess character limits, X weighted counting, tag syntax, or media/cover rules.\n"
            f"2. Read `banyan://contents/{content_id}` (or call `get_content`) and inspect target "
            "account profiles via `list_accounts` / `banyan://accounts/{id}/profile` "
            "(plus `list_tagsets` / `list_hooks` if helpful).\n"
            "3. For each target platform, call `write_variant` with the exact `expected_version` "
            "read in step 2 (use `0` only if the platform variant does not exist yet). "
            "Store raw tag words without `#`.\n"
            "4. Immediately call `validate_variant` for every written variant. Fix every `block` "
            "issue in a `write_variant` -> `validate_variant` loop until `ok = true`.\n"
            "5. Stop after all variants validate cleanly (`valid`) and hand off to the user to "
            "review and click **Approve** in the Banyan UI before calling `prepare_publish`. "
            "Never attempt to self-approve or bypass human gates."
        )
        return {
            "description": f"Draft and validate variants for content {content_id}",
            "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
        }

    if name == "weekly-review":
        raw_rid = args.get("report_id")
        report_ref = "resource `banyan://reports/latest` (or call `generate_report` if none exists yet)"
        if isinstance(raw_rid, str) and raw_rid.strip():
            try:
                rid = uuid.UUID(raw_rid.strip())
            except ValueError as error:
                raise ApiError(422, "INVALID_REQUEST", "report_id must be a valid UUID") from error
            report_ref = f"`get_report(report_id='{rid}')`"

        raw_days = args.get("days", "30")
        days_str = str(raw_days).strip() if raw_days is not None else "30"
        if not days_str.isdigit() or not 1 <= int(days_str) <= 365:
            raise ApiError(422, "INVALID_DAYS", "days must be an integer between 1 and 365")

        prompt_text = (
            f"Run a structured Banyan weekly content operations review (lookback: {days_str} days).\n\n"
            "Follow this sequence:\n"
            f"1. Read the weekly report via {report_ref}.\n"
            "2. Call `get_top_contents(order='top')` and `get_top_contents(order='bottom')` to "
            "inspect top and bottom performers by engagement rate (ER) on the `d7` window.\n"
            f"3. Call `get_history_analytics(dimension='all', days={days_str})` and "
            f"`get_account_analytics(days={days_str})` to inspect platform medians, topic/series "
            "trends (>= 3 contents), format performance (including `x_thread`), 3x/0.3x ER "
            "anomalies, and account growth/alerts. Never sum raw views across platforms and respect "
            "the >= 20 sample threshold before claiming best posting time slots.\n"
            "4. Summarize:\n"
            "   - Top & bottom performers with evidence-backed reasons\n"
            "   - Cross-platform and format takeaways\n"
            "   - Anomalies and missing metric follow-ups\n"
            "   - Next week's scheduled plan\n"
            "5. Call `get_topic_context` and propose 3-5 data-backed next-cycle ideas (if asked, "
            "save them into `inbox` via `add_idea`, never auto-scheduled)."
        )
        return {
            "description": "Structured weekly analytics review and next-cycle ideation",
            "messages": [{"role": "user", "content": {"type": "text", "text": prompt_text}}],
        }

    raise not_found(f"Prompt '{name}'")
