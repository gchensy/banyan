"""The browser-extension channel, server side (docs/05 §5.2, docs/09 §2): channel management, pairing,
the extension's credential, and its tasks through the real worker, on both databases."""

import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from test_identity import _client, actions, add_user, bearer, csrf, login, make_token
from test_publishing import account, approved_content, png, publish, run_jobs, target_of

from banyan.clock import utcnow
from banyan.db.base import Database
from banyan.models import Channel, ExtensionTask
from banyan.services import extension

EXT_ORIGIN = {"Origin": "chrome-extension://abcdefghijklmnop"}


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def new_channel(client: TestClient, name: str = "我的 Chrome") -> dict[str, Any]:
    response = client.post("/api/v1/channels", json={"kind": "extension", "name": name}, headers=csrf(client))
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def pair(client: TestClient, code: str, **headers: str) -> Any:
    return client.post("/api/v1/extension/pair", json={"code": code, "version": "0.1.0"}, headers=headers)


def paired_channel(client: TestClient) -> tuple[str, dict[str, str]]:
    created = new_channel(client)
    response = pair(client, created["pairing"]["code"], **EXT_ORIGIN)
    assert response.status_code == 200, response.text
    return created["channel"]["id"], {**bearer(response.json()["credential"]), **EXT_ORIGIN}


def link(client: TestClient, channel_id: str, *account_ids: str) -> Any:
    return client.post(
        f"/api/v1/channels/{channel_id}/accounts",
        json={"account_ids": list(account_ids)},
        headers=csrf(client),
    )


def claim(client: TestClient, ext: dict[str, str]) -> list[dict[str, Any]]:
    response = client.get("/api/v1/extension/tasks", headers=ext)
    assert response.status_code == 200, response.text
    tasks: list[dict[str, Any]] = response.json()
    return tasks


def queued_target(client: TestClient, db: Database, ext_channel: str, **variant: Any) -> dict[str, Any]:
    """An x account on the extension channel, an approved post, a job, and the worker's dispatch."""
    account_id = account(client, "x", "ana")
    assert link(client, ext_channel, account_id).status_code == 200
    cid = approved_content(client, **variant)
    job = publish(client, {"content_id": cid, "targets": [{"platform": "x"}]})
    assert job.status_code == 201, job.text
    run_jobs(db)
    return target_of(client, job.json()["id"])


# --- channels and pairing ------------------------------------------------------------------------


def test_a_member_creates_and_pairs_their_own_extension_channel(client: TestClient, db: Database) -> None:
    created = new_channel(client)
    channel, pairing = created["channel"], created["pairing"]
    assert (channel["kind"], channel["is_shared"], channel["manageable"], channel["paired_at"]) == (
        "extension",
        False,
        True,
        None,
    )
    assert len(pairing["code"]) == 9 and pairing["code"][4] == "-"

    # Only a person pairs a browser (docs/08 §4.1); and P2 creates extension channels only.
    token = make_token(client, ["read", "write"])
    as_token = client.post("/api/v1/channels", json={"kind": "extension", "name": "x"}, headers=bearer(token))
    assert as_token.status_code == 403 and as_token.json()["error"]["code"] == "HUMAN_ONLY"
    mcp = client.post("/api/v1/channels", json={"kind": "mcp", "name": "x"}, headers=csrf(client))
    assert mcp.status_code == 422

    wrong = pair(client, "AAAA-AAAA", **EXT_ORIGIN)
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "INVALID_PAIRING_CODE"
    # Typed loosely, from the extension's origin: the extension API skips the Origin check.
    paired = pair(client, " " + pairing["code"].lower() + " ", **EXT_ORIGIN)
    assert paired.status_code == 200, paired.text
    credential = paired.json()["credential"]
    assert credential.startswith("banyan_ext_") and paired.json()["channel"]["id"] == channel["id"]
    assert pair(client, pairing["code"], **EXT_ORIGIN).status_code == 400  # one use only

    shown = client.get(f"/api/v1/channels/{channel['id']}").json()
    assert shown["health_status"] == "ok" and shown["extension_version"] == "0.1.0" and shown["paired_at"]
    with db.read_session() as session:
        row = session.get(Channel, uuid.UUID(channel["id"]))
        assert row is not None
        config = row.config_public
    assert credential not in str(config) and "pairing_code_sha256" not in config

    # The credential works only on the extension API, and nothing else works there.
    assert client.get("/api/v1/accounts", headers=bearer(credential)).status_code == 401
    assert client.get("/api/v1/extension/tasks", headers=bearer(token)).status_code == 401
    assert client.get("/api/v1/extension/tasks").status_code == 401  # the cookie alone
    assert client.get("/api/v1/extension/tasks", headers=bearer(credential)).status_code == 200
    # Elsewhere a foreign Origin is still refused.
    refused = client.post("/api/v1/auth/login", json={"login": "ana", "password": "x"}, headers=EXT_ORIGIN)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "CROSS_ORIGIN"

    # A new pairing code leaves the paired extension working until it is used.
    again = client.post(f"/api/v1/channels/{channel['id']}/pairing-code", headers=csrf(client))
    assert again.status_code == 200 and again.json()["code"] != pairing["code"]
    assert client.get("/api/v1/extension/tasks", headers=bearer(credential)).status_code == 200
    assert pair(client, again.json()["code"]).status_code == 200
    assert client.get("/api/v1/extension/tasks", headers=bearer(credential)).status_code == 401

    assert [a for a in actions(db) if a.startswith("channel.")] == [
        "channel.created",
        "channel.pairing_code",
        "channel.paired",
        "channel.pairing_code",
        "channel.paired",
    ]


def test_other_people_cannot_see_or_pair_a_channel(client: TestClient, db: Database, tmp_path: Path) -> None:
    channel_id = new_channel(client)["channel"]["id"]
    add_user(db, "bob")
    with _client(db, tmp_path) as bob:
        login(bob, "bob")
        assert bob.get(f"/api/v1/channels/{channel_id}").status_code == 404
        assert bob.post(f"/api/v1/channels/{channel_id}/pairing-code", headers=csrf(bob)).status_code == 404
        assert (
            bob.patch(
                f"/api/v1/channels/{channel_id}", json={"enabled": False}, headers=csrf(bob)
            ).status_code
            == 404
        )
        assert [c["kind"] for c in bob.get("/api/v1/channels").json()] == ["manual"]


def test_wrong_pairing_codes_are_throttled(client: TestClient) -> None:
    new_channel(client)
    for _ in range(10):
        assert pair(client, "AAAA-AAAA").status_code == 400
    blocked = pair(client, "AAAA-AAAA")
    assert blocked.status_code == 429 and blocked.json()["error"]["details"]["retry_after"] > 0


def test_channel_management_and_account_links(client: TestClient, db: Database) -> None:
    channel_id = new_channel(client)["channel"]["id"]
    h = csrf(client)
    renamed = client.patch(f"/api/v1/channels/{channel_id}", json={"name": "Edge"}, headers=h)
    assert renamed.status_code == 200 and renamed.json()["name"] == "Edge"
    manual = client.get("/api/v1/channels").json()[0]
    assert manual["built_in"] and not manual["manageable"]
    assert client.patch(f"/api/v1/channels/{manual['id']}", json={"name": "m"}, headers=h).status_code == 403
    assert client.delete(f"/api/v1/channels/{manual['id']}", headers=h).status_code == 403

    x, xhs = account(client, "x", "ana"), account(client, "xiaohongshu", "ana-xhs")
    linked = link(client, channel_id, x, xhs, x)
    assert linked.status_code == 200, linked.text
    assert [(row["account_id"], row["is_default_publish"]) for row in linked.json()] == [
        (x, True),
        (xhs, True),
    ]
    assert link(client, channel_id, x).status_code == 200  # linking again changes nothing
    rows = client.get(f"/api/v1/accounts/{x}/channels").json()
    assert len(rows) == 1 and rows[0]["channel"]["id"] == channel_id
    manual_link = link(client, manual["id"], x)
    assert manual_link.status_code == 422 and manual_link.json()["error"]["code"] == "NOT_EXTENSION"

    cleared = client.patch(
        f"/api/v1/accounts/{x}/channels/{channel_id}", json={"is_default_publish": False}, headers=h
    )
    assert cleared.status_code == 200 and cleared.json()["is_default_publish"] is False
    # Without a default the account publishes through the manual channel again.
    job = publish(client, {"content_id": approved_content(client), "targets": [{"platform": "x"}]})
    assert job.json()["targets"][0]["channel"]["kind"] == "manual"

    assert client.delete(f"/api/v1/accounts/{x}/channels/{channel_id}", headers=h).status_code == 204
    assert client.get(f"/api/v1/accounts/{x}/channels").json() == []
    assert client.delete(f"/api/v1/channels/{channel_id}", headers=h).status_code == 204
    assert client.get(f"/api/v1/accounts/{xhs}/channels").json() == []
    assert "channel.deleted" in actions(db)


def test_a_channel_with_publish_records_is_switched_off_not_deleted(client: TestClient, db: Database) -> None:
    channel_id, _ = paired_channel(client)
    queued_target(client, db, channel_id)
    h = csrf(client)
    in_use = client.delete(f"/api/v1/channels/{channel_id}", headers=h)
    assert in_use.status_code == 409 and in_use.json()["error"]["code"] == "CHANNEL_IN_USE"
    off = client.patch(f"/api/v1/channels/{channel_id}", json={"enabled": False}, headers=h)
    assert off.status_code == 200 and off.json()["enabled"] is False
    refused = publish(
        client, {"content_id": approved_content(client), "targets": [{"platform": "x"}]}, key="k2"
    )
    assert refused.status_code == 422 and "CHANNEL_DISABLED" in refused.text


# --- tasks ---------------------------------------------------------------------------------------


def test_fill_in_the_browser_then_publish_by_hand(client: TestClient, db: Database) -> None:
    channel_id, ext = paired_channel(client)
    h = csrf(client)
    material = client.post("/api/v1/materials", files={"file": ("a.png", png())}, headers=h).json()[
        "material"
    ]
    target = queued_target(client, db, channel_id, media=[{"material_id": material["id"]}])
    assert (target["state"], target["channel"]["kind"], target["channel"]["health_status"]) == (
        "filling",
        "extension",
        "ok",
    )

    (task,) = claim(client, ext)
    assert (task["target_id"], task["state"], task["platform_code"]) == (target["id"], "claimed", "x")
    payload = task["payload"]
    assert (
        payload["body"] == "Banyan 0.1 发布"
        and payload["publish_url"]
        # X's dynamic page: the fields the spike verified (docs/05 §5.2).
        and payload["fields"] == ["body", "media"]
    )
    assert claim(client, ext)[0]["id"] == task["id"]  # still there until it is reported

    media = client.get(f"/api/v1/extension/tasks/{task['id']}/media/0", headers=ext)
    assert (
        media.status_code == 200 and media.content == png() and media.headers["content-type"] == "image/png"
    )
    assert client.get(f"/api/v1/extension/tasks/{task['id']}/media/1", headers=ext).status_code == 404

    # Another browser's credential sees nothing of it.
    _, other = paired_channel(client)
    assert claim(client, other) == []
    assert (
        client.post(f"/api/v1/extension/tasks/{task['id']}/filled", json={}, headers=other).status_code == 404
    )

    filled = client.post(
        f"/api/v1/extension/tasks/{task['id']}/filled",
        json={"unfilled": ["tags"], "tab_url": "https://x.com/compose/post"},
        headers=ext,
    )
    assert filled.status_code == 200 and filled.json()["state"] == "filled"
    target = target_of(client, target["job_id"])
    assert (target["state"], target["filled_url"]) == ("awaiting_manual", "https://x.com/compose/post")
    assert target["logs"][-1]["detail"] == {"unfilled": ["tags"]}
    assert claim(client, ext) == []

    bad = client.post(
        f"/api/v1/extension/tasks/{task['id']}/published", json={"post_url": "x.com/1"}, headers=ext
    )
    assert bad.status_code == 422
    url = "https://x.com/ana/status/1"
    for _ in range(2):  # a repeated report changes nothing
        done = client.post(
            f"/api/v1/extension/tasks/{task['id']}/published", json={"post_url": url}, headers=ext
        )
        assert done.status_code == 200 and done.json()["state"] == "published"
    target = target_of(client, target["job_id"])
    assert (target["state"], target["post_url"]) == ("success", url)
    assert actions(db).count("publish.link_captured") == 1


def test_a_person_can_still_paste_the_link_when_the_extension_cannot(
    client: TestClient, db: Database
) -> None:
    channel_id, ext = paired_channel(client)
    target = queued_target(client, db, channel_id)
    (task,) = claim(client, ext)
    client.post(f"/api/v1/extension/tasks/{task['id']}/filled", json={}, headers=ext)
    done = client.post(
        f"/api/v1/publish-targets/{target['id']}/manual-done",
        json={"post_url": "https://x.com/ana/status/2"},
        headers=csrf(client),
    )
    assert done.status_code == 200 and done.json()["state"] == "success"
    # The extension's late report is accepted for the task and leaves the target alone.
    late = client.post(
        f"/api/v1/extension/tasks/{task['id']}/published", json={"post_url": "https://x.com/3"}, headers=ext
    )
    assert late.status_code == 200
    assert target_of(client, target["job_id"])["post_url"] == "https://x.com/ana/status/2"


def test_cancelling_withdraws_the_task(client: TestClient, db: Database) -> None:
    channel_id, ext = paired_channel(client)
    target = queued_target(client, db, channel_id)
    cancelled = client.post(f"/api/v1/publish-targets/{target['id']}/cancel", headers=csrf(client))
    assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"
    assert claim(client, ext) == []
    with db.read_session() as session:
        assert session.scalars(select(ExtensionTask.state)).all() == ["cancelled"]
    assert run_jobs(db) == 0  # nothing to call: no publish.cancel job for the extension


def test_a_failed_fill_can_be_retried_with_a_new_task(client: TestClient, db: Database) -> None:
    channel_id, ext = paired_channel(client)
    target = queued_target(client, db, channel_id)
    (first,) = claim(client, ext)
    failed = client.post(
        f"/api/v1/extension/tasks/{first['id']}/failed", json={"error": "editor not found"}, headers=ext
    )
    assert failed.status_code == 200 and failed.json()["state"] == "failed"
    target = target_of(client, target["job_id"])
    assert (target["state"], target["error_code"], target["error_params"]) == (
        "failed",
        "PREFILL_FAILED",
        {"error": "editor not found"},
    )
    assert (
        client.post(f"/api/v1/publish-targets/{target['id']}/retry", headers=csrf(client)).status_code == 200
    )
    run_jobs(db)
    (second,) = claim(client, ext)
    assert second["id"] != first["id"]
    # A late report on the old attempt does not touch the new one.
    client.post(f"/api/v1/extension/tasks/{first['id']}/filled", json={}, headers=ext)
    assert target_of(client, target["job_id"])["state"] == "filling"


def test_an_offline_extension_goes_down_and_its_tasks_fail(client: TestClient, db: Database) -> None:
    channel_id, ext = paired_channel(client)
    target = queued_target(client, db, channel_id)
    extension.sweep(db)  # nothing is late yet
    assert target_of(client, target["job_id"])["state"] == "filling"

    long_ago = utcnow() - timedelta(minutes=11)
    with db.session() as session:
        session.execute(update(Channel).where(Channel.kind == "extension").values(health_checked_at=long_ago))
        session.execute(update(ExtensionTask).values(created_at=long_ago))
        session.commit()
    extension.sweep(db)
    channel = client.get(f"/api/v1/channels/{channel_id}").json()
    assert channel["health_status"] == "down" and channel["health_error"]
    target = target_of(client, target["job_id"])
    assert (target["state"], target["error_code"]) == ("failed", "EXTENSION_OFFLINE")

    # Offline is not a reason to refuse new work: the task waits for the browser to come back.
    job = publish(client, {"content_id": approved_content(client), "targets": [{"platform": "x"}]}, key="k2")
    run_jobs(db)
    assert target_of(client, job.json()["id"])["state"] == "filling"
    assert len(claim(client, ext)) == 1
    assert client.get(f"/api/v1/channels/{channel_id}").json()["health_status"] == "ok"


def test_a_switched_off_channel_locks_its_extension_out(client: TestClient) -> None:
    channel_id, ext = paired_channel(client)
    client.patch(f"/api/v1/channels/{channel_id}", json={"enabled": False}, headers=csrf(client))
    assert client.get("/api/v1/extension/tasks", headers=ext).status_code == 401


def test_a_busy_online_extension_is_not_taken_for_offline(client: TestClient, db: Database) -> None:
    channel_id, ext = paired_channel(client)
    account_id = account(client, "x", "ana")
    link(client, channel_id, account_id)
    for n in range(7):
        publish(client, {"content_id": approved_content(client), "targets": [{"platform": "x"}]}, key=f"k{n}")
    run_jobs(db)
    first = claim(client, ext)
    assert len(first) == 5  # five new ones per poll
    # The person has not finished those tabs; the queue behind them still moves.
    assert len(claim(client, ext)) == 7
    with db.session() as session:
        session.execute(update(ExtensionTask).values(created_at=utcnow() - timedelta(minutes=30)))
        session.commit()
    extension.sweep(db)  # old tasks, but the extension checked in just now
    with db.read_session() as session:
        assert set(session.scalars(select(ExtensionTask.state))) == {"claimed"}

    # Claimed tasks fail only once the extension has been gone an hour.
    with db.session() as session:
        long_ago = utcnow() - timedelta(minutes=30)
        session.execute(update(Channel).where(Channel.kind == "extension").values(health_checked_at=long_ago))
        session.commit()
    extension.sweep(db)
    with db.read_session() as session:
        assert set(session.scalars(select(ExtensionTask.state))) == {"claimed"}
    with db.session() as session:
        session.execute(
            update(Channel)
            .where(Channel.kind == "extension")
            .values(health_checked_at=utcnow() - timedelta(hours=2))
        )
        session.commit()
    extension.sweep(db)
    with db.read_session() as session:
        assert set(session.scalars(select(ExtensionTask.state))) == {"failed"}


def test_an_admin_can_switch_off_a_members_extension(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    channel_id = new_channel(client)["channel"]["id"]
    add_user(db, "root", role="admin")
    with _client(db, tmp_path) as admin:
        login(admin, "root")
        off = admin.patch(f"/api/v1/channels/{channel_id}", json={"enabled": False}, headers=csrf(admin))
        assert off.status_code == 200 and off.json()["enabled"] is False


def test_pairing_and_renaming_are_checked(client: TestClient) -> None:
    channel_id = new_channel(client)["channel"]["id"]
    h = csrf(client)
    blank = client.patch(f"/api/v1/channels/{channel_id}", json={"name": "   "}, headers=h)
    assert blank.status_code == 422
    client.patch(f"/api/v1/channels/{channel_id}", json={"enabled": False}, headers=h)
    refused = client.post(f"/api/v1/channels/{channel_id}/pairing-code", headers=h)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "CHANNEL_DISABLED"
