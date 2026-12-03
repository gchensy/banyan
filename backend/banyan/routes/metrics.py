"""Post metrics: read and enter them by hand (docs/09 §2). ``post`` is a published target."""

import uuid

from fastapi import APIRouter, Request, status

from ..deps import Reader, ReadSession, Writer, WriteSession, client_ip
from ..schemas.analytics import SnapshotIn, SnapshotOut
from ..services import metrics

router = APIRouter(prefix="/posts", tags=["metrics"])


@router.get("/{target_id}/metrics", response_model=list[SnapshotOut])
def list_metrics(target_id: uuid.UUID, actor: Reader, session: ReadSession) -> list[SnapshotOut]:
    return [SnapshotOut.model_validate(s) for s in metrics.list_snapshots(session, actor, target_id)]


@router.post("/{target_id}/metrics", response_model=SnapshotOut, status_code=status.HTTP_201_CREATED)
def record_metrics(
    target_id: uuid.UUID, body: SnapshotIn, actor: Writer, request: Request, session: WriteSession
) -> SnapshotOut:
    """Numbers read off the platform. The window (d1 / d7 / d30, else custom) follows from
    ``captured_at`` and the publish time (docs/06 §3)."""
    snapshot = metrics.record(
        session,
        actor,
        target_id,
        body.model_dump(include={"views", "likes", "comments", "shares", "saves"}),
        captured_at=body.captured_at,
        raw=body.raw,
        ip=client_ip(request),
    )
    session.commit()
    return SnapshotOut.model_validate(snapshot)


@router.delete("/{target_id}/metrics/{snapshot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_metrics(
    target_id: uuid.UUID, snapshot_id: uuid.UUID, actor: Writer, request: Request, session: WriteSession
) -> None:
    """Remove a hand-entered reading (a typo); collected readings stay."""
    metrics.delete(session, actor, target_id, snapshot_id, ip=client_ip(request))
    session.commit()
