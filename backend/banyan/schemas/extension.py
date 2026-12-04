"""The browser extension's own API (docs/05 §5.2, docs/09 §2): pairing, then tasks."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from .common import Model


class PairIn(Model):
    code: str = Field(min_length=4, max_length=20)
    # The extension's own version, shown on the channel; informational only.
    version: str | None = Field(default=None, max_length=40)


class PairedChannel(Model):
    id: uuid.UUID
    name: str


class PairedOut(Model):
    """``credential`` is shown once; Banyan keeps only its hash. Send it as ``Authorization: Bearer``."""

    credential: str
    channel: PairedChannel


class ExtensionTaskOut(Model):
    """One page to fill. ``payload`` is the frozen post (``title``, ``body``, ``tags``, ``media``…), plus
    ``publish_url`` (the page to open) and ``fields`` (what the extension may fill on it). Media files
    are fetched one by one from ``/extension/tasks/{id}/media/{n}``, n being the index in ``media``."""

    id: uuid.UUID
    target_id: uuid.UUID
    platform_code: str
    state: Literal["queued", "claimed", "filled", "failed", "published", "cancelled"]
    scheduled: bool = Field(
        default=False,
        description="True when the target was scheduled: notify first, open the publish tab on click",
    )
    payload: dict[str, Any]
    created_at: datetime


class FilledIn(Model):
    # Fields of ``payload.fields`` the extension could not fill; the person copies them by hand.
    unfilled: list[str] = Field(default_factory=list, max_length=20)
    # The tab's URL, so the publish centre can say which tab to check.
    tab_url: str | None = Field(default=None, max_length=1000)


class FailedIn(Model):
    error: str = Field(min_length=1, max_length=500)


class PublishedIn(Model):
    post_url: str = Field(min_length=1, max_length=1000)
