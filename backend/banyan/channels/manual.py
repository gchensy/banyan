"""The manual channel (docs/05 §5.1): always available, and the fallback for everything.

Banyan prepares the publish package (the frozen payload plus the platform's publish page); the
person copies it, publishes on the platform and pastes the link back (``manual-done``). Nothing is
filled or submitted for them, so every target ends in ``awaiting_manual``.
"""

from datetime import datetime

from .base import ChannelHealth, FillResult, ReconcileResult, SubmitResult, TargetSnapshot


class ManualPublisher:
    kind = "manual"
    timeout_s = 10.0

    async def health(self) -> ChannelHealth:
        return ChannelHealth("ok")

    async def fill(self, target: TargetSnapshot) -> FillResult:
        return FillResult("awaiting_manual")

    async def submit(self, target: TargetSnapshot, handle: str | None) -> SubmitResult:
        # Unreachable: manual targets never become ``ready``. Say so rather than pretend.
        return SubmitResult("failed", error="The manual channel never submits; publish on the platform")

    async def reconcile(
        self, target: TargetSnapshot, *, started_at: datetime | None = None
    ) -> ReconcileResult:
        return ReconcileResult("still_unknown", error="The manual channel does not support reconciliation")

    async def cancel(self, handle: str) -> None:
        return None
