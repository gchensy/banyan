"""Accounts, channels and the material library (docs/04, docs/07, docs/09 §2) — on both databases."""

import io
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_identity import BASE, _client, actions, add_user, bearer, csrf, login, make_token

from banyan import media
from banyan.db.base import Database
from banyan.errors import ApiError
from banyan.models import MANUAL_CHANNEL_ID


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def png(width: int, height: int, colour: str = "teal") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(buffer, "PNG")
    return buffer.getvalue()


def jpeg(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "orange").save(buffer, "JPEG")
    return buffer.getvalue()


def upload(client: TestClient, name: str, data: bytes, **form: str) -> Any:
    return client.post("/api/v1/materials", files={"file": (name, data)}, data=form, headers=csrf(client))


def text(client: TestClient, **body: Any) -> Any:
    return client.post("/api/v1/materials/text", json=body, headers=csrf(client))


# --- accounts ------------------------------------------------------------------------------------


def test_accounts_crud_and_one_default_per_platform(client: TestClient, db: Database) -> None:
    h = csrf(client)
    first = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "@banyan"}, headers=h)
    assert first.status_code == 201, first.text
    a = first.json()
    assert (a["display_name"], a["handle"], a["is_default"], a["status"]) == (
        "@banyan",
        "@banyan",
        True,
        "active",
    )
    assert a["profile_url"] == "https://x.com/banyan"

    second = client.post(
        "/api/v1/accounts",
        json={"platform_code": "x", "handle": "side", "display_name": "Side", "positioning": "AI 工具"},
        headers=h,
    ).json()
    assert second["is_default"] is False
    client.post("/api/v1/accounts", json={"platform_code": "zhihu", "handle": "z"}, headers=h)

    listed = client.get("/api/v1/accounts", params={"platform": "x"}).json()
    assert listed["total"] == 2 and [i["handle"] for i in listed["items"]] == ["@banyan", "side"]

    switched = client.patch(f"/api/v1/accounts/{second['id']}", json={"is_default": True}, headers=h)
    assert switched.status_code == 200 and switched.json()["is_default"] is True
    assert client.get(f"/api/v1/accounts/{a['id']}").json()["is_default"] is False

    edited = client.patch(
        f"/api/v1/accounts/{a['id']}", json={"cadence": " 每周三篇 ", "status": "disabled"}, headers=h
    ).json()
    assert (edited["cadence"], edited["status"]) == ("每周三篇", "disabled")

    assert client.delete(f"/api/v1/accounts/{a['id']}", headers=h).status_code == 204
    assert client.get(f"/api/v1/accounts/{a['id']}").status_code == 404
    again = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "@banyan"}, headers=h)
    assert again.status_code == 201  # a deleted account's handle can be added again
    assert actions(db).count("account.created") == 4
    assert {"account.updated", "account.deleted"} <= set(actions(db))


def test_account_refusals(client: TestClient) -> None:
    h = csrf(client)
    created = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "dup"}, headers=h).json()
    duplicate = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "dup"}, headers=h)
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "ACCOUNT_EXISTS"
    unknown = client.post("/api/v1/accounts", json={"platform_code": "myspace"}, headers=h)
    assert unknown.status_code == 422 and unknown.json()["error"]["code"] == "UNKNOWN_PLATFORM"
    # expiring/expired come from health checks, not from people
    status = client.patch(f"/api/v1/accounts/{created['id']}", json={"status": "expired"}, headers=h)
    assert status.status_code == 422
    other = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "other"}, headers=h).json()
    rename = client.patch(f"/api/v1/accounts/{other['id']}", json={"handle": "dup"}, headers=h)
    assert rename.status_code == 409


def test_accounts_are_private_and_bounded_by_token_scope(db: Database, tmp_path: Path) -> None:
    add_user(db, "ana")
    add_user(db, "bob")
    with _client(db, tmp_path) as ana, _client(db, tmp_path) as bo:
        login(ana, "ana")
        login(bo, "bob")
        mine = ana.post("/api/v1/accounts", json={"platform_code": "x", "handle": "a"}, headers=csrf(ana))
        account_id = mine.json()["id"]
        assert bo.get(f"/api/v1/accounts/{account_id}").status_code == 404
        assert bo.get("/api/v1/accounts").json()["total"] == 0
        assert bo.delete(f"/api/v1/accounts/{account_id}", headers=csrf(bo)).status_code == 404
        # bo may use the same handle: uniqueness is per user
        same = bo.post("/api/v1/accounts", json={"platform_code": "x", "handle": "a"}, headers=csrf(bo))
        assert same.status_code == 201

        reader = make_token(ana, ["read"])
    with TestClient(ana.app, base_url=BASE) as agent:
        assert agent.get("/api/v1/accounts", headers=bearer(reader)).json()["total"] == 1
        refused = agent.post("/api/v1/accounts", json={"platform_code": "x"}, headers=bearer(reader))
        assert refused.status_code == 403


# --- channels ------------------------------------------------------------------------------------


def test_the_manual_channel_is_built_in(client: TestClient) -> None:
    listed = client.get("/api/v1/channels").json()
    assert [(c["id"], c["kind"], c["built_in"], c["health_status"]) for c in listed] == [
        (str(MANUAL_CHANNEL_ID), "manual", True, "ok")
    ]
    assert client.get(f"/api/v1/channels/{MANUAL_CHANNEL_ID}").json()["name"] == "Manual"
    assert client.get("/api/v1/channels/0190f1a8-0000-7000-8000-000000000000").status_code == 404


# --- materials: uploads --------------------------------------------------------------------------


def test_image_upload_probes_thumbnails_and_serves_safely(client: TestClient, tmp_path: Path) -> None:
    data = png(600, 800)
    created = upload(client, "cover.png", data, tags="封面, #AI", license="original")
    assert created.status_code == 201, created.text
    body = created.json()
    m = body["material"]
    assert body["deduplicated"] is False
    assert (m["kind"], m["mime"], m["width"], m["height"], m["size_bytes"]) == (
        "image",
        "image/png",
        600,
        800,
        len(data),
    )
    assert (m["title"], m["tags"], m["license"], m["has_thumbnail"]) == (
        "cover",
        ["封面", "AI"],
        "original",
        True,
    )

    original = client.get(f"/api/v1/materials/{m['id']}/file")
    assert original.status_code == 200 and original.content == data
    assert original.headers["content-type"] == "image/png"
    assert original.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in original.headers["content-security-policy"]
    thumb = client.get(f"/api/v1/materials/{m['id']}/file", params={"variant": "thumb"})
    assert thumb.headers["content-type"] == "image/webp"
    with Image.open(io.BytesIO(thumb.content)) as image:
        assert image.size == (384, 512)  # long edge 512, ratio kept

    # the same bytes again: the existing material, not a copy
    again = upload(client, "renamed.png", data)
    assert again.status_code == 200
    assert again.json() == {"material": m, "deduplicated": True}
    stored = list((tmp_path / "media").rglob("orig.*"))
    assert len(stored) == 1 and not list((tmp_path / "media").glob(".upload-*"))


def test_documents_audio_and_video_are_told_apart_by_their_bytes(client: TestClient) -> None:
    md = upload(client, "notes.md", "# 标题\n\n正文".encode()).json()["material"]
    assert (md["kind"], md["mime"], md["has_thumbnail"]) == ("document", "text/markdown", False)
    plain = upload(client, "notes.md.txt", b"just text").json()["material"]
    assert plain["mime"] == "text/plain"
    pdf = upload(client, "a.bin", b"%PDF-1.7\n%...\n").json()["material"]
    assert (pdf["kind"], pdf["mime"]) == ("document", "application/pdf")
    clip = upload(client, "clip.png", b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2").json()["material"]
    assert (clip["kind"], clip["mime"]) == ("video", "video/mp4")  # the name says png; the bytes win
    song = upload(client, "song", b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 32).json()["material"]
    assert (song["kind"], song["mime"]) == ("audio", "audio/mpeg")


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'),
        ("page.txt", b"  <!DOCTYPE html><html><body>hi</body></html>"),
        ("data.xml", b'<?xml version="1.0"?><a/>'),
        ("blob.bin", b"\x00\x01\x02\x03binary"),
        ("latin1.txt", "café".encode("latin-1")),
    ],
)
def test_markup_and_unknown_files_are_refused(
    client: TestClient, tmp_path: Path, name: str, data: bytes
) -> None:
    refused = upload(client, name, data)
    assert refused.status_code == 415 and refused.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"
    assert not list((tmp_path / "media").rglob("*.*"))  # the temporary file is gone too


def test_upload_limits(db: Database, tmp_path: Path) -> None:
    add_user(db, "ana")
    with _client(db, tmp_path, max_upload_mb=1) as client:
        login(client, "ana")
        just_over = upload(client, "big.txt", b"a" * (1024 * 1024 + 1))
        assert just_over.status_code == 413 and just_over.json()["error"]["code"] == "FILE_TOO_LARGE"
        # far over: refused by the body limit before the upload is read at all
        huge = upload(client, "huge.txt", b"a" * (2 * 1024 * 1024))
        assert huge.status_code == 413 and huge.json()["error"]["code"] == "REQUEST_TOO_LARGE"
        empty = upload(client, "empty.txt", b"")
        assert empty.status_code == 422 and empty.json()["error"]["code"] == "EMPTY_FILE"
        # JSON bodies are capped well below the upload limit
        note = client.post(
            "/api/v1/accounts",
            json={"platform_code": "x", "notes": "a" * (1024 * 1024)},
            headers=csrf(client),
        )
        assert note.status_code == 413
        assert not list((tmp_path / "media").rglob("*.*"))


def test_upload_rejects_a_bad_license_before_storing_anything(client: TestClient, tmp_path: Path) -> None:
    refused = upload(client, "a.png", png(10, 10), license="original", license_expires_on="2027-01-01")
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "INVALID_LICENSE"
    assert not (tmp_path / "media").exists() or not list((tmp_path / "media").rglob("*.*"))


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
def test_video_size_and_duration_come_from_ffprobe(client: TestClient, tmp_path: Path) -> None:
    path = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x568:d=2",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        timeout=60,
    )
    m = upload(client, "clip.mp4", path.read_bytes()).json()["material"]
    assert (m["kind"], m["width"], m["height"], m["duration_s"]) == ("video", 320, 568, 2)
    assert m["has_thumbnail"] is False


# --- materials: text, search, edits --------------------------------------------------------------


def test_text_materials(client: TestClient) -> None:
    tagset = text(client, kind="tagset", title="AI 标签", body="#AI\n\n＃效率 \n#开源#", tags=["常用"])
    assert tagset.status_code == 201, tagset.text
    assert tagset.json()["body"] == "AI\n效率\n开源"
    hook = text(client, kind="hook", body="你知道吗？").json()
    assert (hook["title"], hook["has_file"], hook["license"]) == ("hook", False, "original")
    assert client.get(f"/api/v1/materials/{hook['id']}/file").status_code == 404
    assert text(client, kind="image", body="x").status_code == 422
    assert text(client, kind="note", body="   ").json()["error"]["code"] == "EMPTY_BODY"


def test_search_filters(client: TestClient) -> None:
    portrait = upload(client, "portrait.png", png(300, 400), tags="封面", license="licensed").json()[
        "material"
    ]
    wide = upload(client, "wide.jpg", jpeg(1600, 900), tags="banner").json()["material"]
    note = text(client, kind="note", title="100% 原创", body="Banyan 的 Notes", tags=["封面"]).json()
    text(client, kind="hook", title="percent", body="no sign here")

    def ids(**params: Any) -> list[str]:
        return [m["id"] for m in client.get("/api/v1/materials", params=params).json()["items"]]

    assert ids(kind="image") == [wide["id"], portrait["id"]]  # newest first
    assert ids(tag="#封面") == [note["id"], portrait["id"]]
    assert ids(q="notes") == [note["id"]]  # case-insensitive, in the body too
    assert ids(q="100%") == [note["id"]]  # % is a literal, not a wildcard
    assert ids(ratio="3:4") == [portrait["id"]]
    assert ids(ratio="16:9") == [wide["id"]]
    assert ids(min_width=1000) == [wide["id"]]
    assert ids(min_height=401) == [wide["id"]]
    assert ids(license="licensed") == [portrait["id"]]
    page = client.get("/api/v1/materials", params={"limit": 2, "offset": 1}).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    bad = client.get("/api/v1/materials", params={"ratio": "wide"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_RATIO"


def test_editing_and_deleting_materials(client: TestClient, db: Database, tmp_path: Path) -> None:
    h = csrf(client)
    data = png(50, 50)
    m = upload(client, "a.png", data).json()["material"]
    url = f"/api/v1/materials/{m['id']}"

    licensed = client.patch(url, json={"license": "licensed", "license_expires_on": "2027-06-30"}, headers=h)
    assert (licensed.json()["license"], licensed.json()["license_expires_on"]) == ("licensed", "2027-06-30")
    # moving away from "licensed" drops the date rather than failing on it
    original = client.patch(url, json={"license": "original"}, headers=h).json()
    assert (original["license"], original["license_expires_on"]) == ("original", None)
    dated = client.patch(url, json={"license_expires_on": "2027-06-30"}, headers=h)
    assert dated.status_code == 422 and dated.json()["error"]["code"] == "INVALID_LICENSE"

    edited = client.patch(
        url, json={"title": " 封面 ", "tags": ["#a", "a", "b"], "body": "ignored"}, headers=h
    )
    assert (edited.json()["title"], edited.json()["tags"], edited.json()["body"]) == (
        "封面",
        ["a", "b"],
        None,
    )

    assert client.delete(url, headers=h).status_code == 204
    assert client.get(url).status_code == 404
    assert client.get(f"{url}/file").status_code == 404
    assert list((tmp_path / "media").rglob("orig.png"))  # kept for posts that used it
    fresh = upload(client, "a.png", data)
    assert fresh.status_code == 201 and fresh.json()["material"]["id"] != m["id"]
    assert {"material.created", "material.updated", "material.deleted"} <= set(actions(db))


def test_materials_are_private(db: Database, tmp_path: Path) -> None:
    add_user(db, "ana")
    add_user(db, "bob")
    with _client(db, tmp_path) as ana, _client(db, tmp_path) as bo:
        login(ana, "ana")
        login(bo, "bob")
        data = png(20, 20)
        m = upload(ana, "a.png", data).json()["material"]
        assert bo.get(f"/api/v1/materials/{m['id']}").status_code == 404
        assert bo.get(f"/api/v1/materials/{m['id']}/file").status_code == 404
        assert bo.get("/api/v1/materials").json()["total"] == 0
        # dedupe is per user: bo's copy is bo's own material
        theirs = upload(bo, "a.png", data)
        assert theirs.status_code == 201 and theirs.json()["material"]["id"] != m["id"]

        writer = make_token(ana, ["read", "write"])
    with TestClient(ana.app, base_url=BASE) as agent:
        by_agent = agent.post(
            "/api/v1/materials", files={"file": ("b.png", png(30, 30))}, headers=bearer(writer)
        )
        assert by_agent.status_code == 201


def test_stored_paths_cannot_leave_the_media_directory(tmp_path: Path) -> None:
    (tmp_path / "media").mkdir()
    (tmp_path / "secrets.env").write_text("x")
    for bad in ("../secrets.env", "media/../secrets.env", "/etc/passwd", "secrets.env"):
        with pytest.raises(ApiError):
            media.resolve(tmp_path, bad)
    assert media.resolve(tmp_path, "media/ab/cd/orig.png") == (tmp_path / "media/ab/cd/orig.png").resolve()


def test_sniffing_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cut = tmp_path / "cut.txt"
    cut.write_text("你好", encoding="utf-8")  # 6 bytes; reading 4 cuts the second character
    assert media._is_text(cut, limit=4)
    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"ok \xff\xfe")
    assert not media._is_text(bad, limit=4096)

    big = tmp_path / "big.png"
    big.write_bytes(png(100, 100))
    monkeypatch.setattr(media, "MAX_PIXELS", 5000)  # below Pillow's own refusal at twice its limit
    with pytest.raises(ApiError) as refused:
        media.sniff(big)
    assert refused.value.code == "IMAGE_TOO_LARGE"


def test_upload_tags_and_tag_filters(client: TestClient) -> None:
    m = upload(client, "a.png", png(10, 10), tags="封面，#AI, ,AI").json()["material"]
    assert m["tags"] == ["封面", "AI"]
    assert client.get("/api/v1/materials", params={"tag": "#"}).json()["total"] == 1  # blank: no filter
    too_many = upload(client, "b.png", png(11, 11), tags=",".join(f"t{i}" for i in range(51)))
    assert too_many.status_code == 422 and too_many.json()["error"]["code"] == "TOO_MANY_TAGS"


# --- review fixes --------------------------------------------------------------------------------


def test_heic_and_damaged_images_are_refused(client: TestClient, tmp_path: Path) -> None:
    heic = upload(client, "IMG_0001.HEIC", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic")
    assert heic.status_code == 415
    avif = upload(client, "a.avif", b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00avifmif1miaf")
    assert avif.status_code == 415
    data = png(200, 200, "red")
    cut = upload(client, "cut.png", data[: len(data) // 2])
    assert cut.status_code == 422 and cut.json()["error"]["code"] == "INVALID_IMAGE"
    assert not list((tmp_path / "media").rglob("*.*"))


def test_deleting_the_default_account_hands_the_default_on(client: TestClient) -> None:
    h = csrf(client)
    first = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "a"}, headers=h).json()
    second = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "b"}, headers=h).json()
    third = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "c"}, headers=h).json()
    client.patch(f"/api/v1/accounts/{second['id']}", json={"status": "disabled"}, headers=h)
    client.delete(f"/api/v1/accounts/{first['id']}", headers=h)
    defaults = [a["handle"] for a in client.get("/api/v1/accounts").json()["items"] if a["is_default"]]
    assert defaults == ["c"]  # active accounts first, then the oldest
    client.delete(f"/api/v1/accounts/{third['id']}", headers=h)
    assert client.get(f"/api/v1/accounts/{second['id']}").json()["is_default"] is True


def test_a_derived_profile_link_follows_the_handle(client: TestClient) -> None:
    h = csrf(client)
    derived = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "old"}, headers=h).json()
    renamed = client.patch(f"/api/v1/accounts/{derived['id']}", json={"handle": "new"}, headers=h).json()
    assert renamed["profile_url"] == "https://x.com/new"
    custom = client.post(
        "/api/v1/accounts",
        json={"platform_code": "x", "handle": "me", "profile_url": "https://example.com/me"},
        headers=h,
    ).json()
    kept = client.patch(f"/api/v1/accounts/{custom['id']}", json={"handle": "me2"}, headers=h).json()
    assert kept["profile_url"] == "https://example.com/me"


def test_a_lost_race_is_a_conflict_not_a_crash(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from banyan.services import accounts

    h = csrf(client)
    client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "dup"}, headers=h)
    # as if another request inserted the same handle between our check and our insert
    monkeypatch.setattr(accounts, "_ensure_handle_free", lambda *args: None)
    raced = client.post("/api/v1/accounts", json={"platform_code": "x", "handle": "dup"}, headers=h)
    assert raced.status_code == 409 and raced.json()["error"]["code"] == "ACCOUNT_CONFLICT"
