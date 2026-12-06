"""The browser extension's API (docs/05 §5.2, docs/09 §2).

Pairing is public and throttled: the one-time code is the secret. Everything else takes only the
extension's credential (``Authorization: Bearer banyan_ext_…``) and sees only its own channel's
tasks; the credential works nowhere else, and no cookie or API token works here.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse

from ..deps import DatabaseDep, ReadSession, SettingsDep, WriteSession, client_ip
from ..errors import ApiError, unauthenticated
from ..schemas.extension import (
    ExtensionTaskOut,
    FailedIn,
    FilledIn,
    PairedChannel,
    PairedOut,
    PairIn,
    PublishedIn,
)
from ..services import extension
from ..services.ratelimit import FailureLimiter

router = APIRouter(prefix="/extension", tags=["extension"])


def extension_channel_id(request: Request, db: DatabaseDep) -> uuid.UUID:
    """Checked in a read session of its own, so a media download never holds SQLite's write lock."""
    authorization = request.headers.get("authorization", "")
    if authorization[:7].lower() == "bearer ":
        with db.read_session() as session:
            channel = extension.authenticate(session, authorization[7:].strip())
            if channel is not None:
                return channel.id
    raise unauthenticated()


ChannelId = Annotated[uuid.UUID, Depends(extension_channel_id)]


def _throttle(request: Request) -> FailureLimiter:
    # Ten wrong codes per address per 15 minutes (main.py); a code has 32^8 values and lives 15 minutes.
    limiter: FailureLimiter = request.app.state.pairing_throttle
    return limiter


@router.post("/pair", response_model=PairedOut)
def pair(body: PairIn, request: Request, session: WriteSession) -> PairedOut:
    ip = client_ip(request)
    throttle = _throttle(request)
    wait = throttle.blocked_for(str(ip))
    if wait:
        raise ApiError(
            429,
            "TOO_MANY_ATTEMPTS",
            "Too many wrong pairing codes; try again later",
            {"retry_after": int(wait) + 1},
        )
    try:
        channel, credential = extension.pair(session, body.code, version=body.version, ip=ip)
    except ApiError as exc:
        if exc.code == "INVALID_PAIRING_CODE":
            throttle.fail(str(ip))
        raise
    session.commit()
    return PairedOut(credential=credential, channel=PairedChannel(id=channel.id, name=channel.name))


@router.get("/tasks", response_model=list[ExtensionTaskOut])
def claim_tasks(channel_id: ChannelId, session: WriteSession) -> list[dict[str, Any]]:
    """Claim this channel's waiting tasks (at most five), and those claimed before but not reported:
    a restarted browser picks up where it was. Calling this is also the extension's heartbeat."""
    tasks = extension.claim(session, extension.load_channel(session, channel_id))
    session.commit()
    return [extension.task_out(task) for task in tasks]


@router.get("/tasks/{task_id}/media/{index}", response_class=FileResponse)
def task_media(
    task_id: uuid.UUID, index: int, channel_id: ChannelId, session: ReadSession, settings: SettingsDep
) -> FileResponse:
    path, mime = extension.media_file(session, channel_id, task_id, index, settings.data_dir)
    return FileResponse(
        path,
        media_type=mime,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.post("/tasks/{task_id}/filled", response_model=ExtensionTaskOut)
def task_filled(
    task_id: uuid.UUID, body: FilledIn, channel_id: ChannelId, request: Request, session: WriteSession
) -> dict[str, Any]:
    task = extension.report_filled(
        session,
        extension.load_channel(session, channel_id),
        task_id,
        unfilled=body.unfilled,
        tab_url=body.tab_url,
        ip=client_ip(request),
    )
    session.commit()
    return extension.task_out(task)


@router.post("/tasks/{task_id}/failed", response_model=ExtensionTaskOut)
def task_failed(
    task_id: uuid.UUID, body: FailedIn, channel_id: ChannelId, request: Request, session: WriteSession
) -> dict[str, Any]:
    task = extension.report_failed(
        session,
        extension.load_channel(session, channel_id),
        task_id,
        error=body.error,
        ip=client_ip(request),
    )
    session.commit()
    return extension.task_out(task)


@router.post("/tasks/{task_id}/published", response_model=ExtensionTaskOut)
def task_published(
    task_id: uuid.UUID, body: PublishedIn, channel_id: ChannelId, request: Request, session: WriteSession
) -> dict[str, Any]:
    task = extension.report_published(
        session,
        extension.load_channel(session, channel_id),
        task_id,
        post_url=body.post_url,
        ip=client_ip(request),
    )
    session.commit()
    return extension.task_out(task)
