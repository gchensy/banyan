"""The browser-extension channel (docs/05 §5.2): fill-only, in the person's own browser.

There is nothing to call here: "filling" means queuing a task that the extension claims over HTTP
(services/extension.py), so fill() only names the task. The extension never submits, and a queued
task is withdrawn by the service itself (publishing._enqueue_cancel).
"""

from datetime import datetime

from ..ids import new_id
from .base import ChannelHealth, FillResult, ReconcileResult, SubmitResult, TargetSnapshot


class ExtensionPublisher:
    kind = "extension"
    timeout_s = 10.0

    async def health(self) -> ChannelHealth:
        # Kept on the channel row: every claim refreshes it, the minute sweep marks it down.
        return ChannelHealth("unknown")

    async def fill(self, target: TargetSnapshot) -> FillResult:
        return FillResult("filling", handle=str(new_id()))

    async def submit(self, target: TargetSnapshot, handle: str | None) -> SubmitResult:
        return SubmitResult("failed", error="The browser extension never submits; publish on the platform")

    async def reconcile(
        self, target: TargetSnapshot, *, started_at: datetime | None = None
    ) -> ReconcileResult:
        return ReconcileResult("still_unknown", error="The browser extension does not support reconciliation")

    async def cancel(self, handle: str) -> None:
        return None
