"""Material platform aspect-ratio cropping (docs/07 §3.1, docs/09 §2) — on both databases."""

import hashlib
import io
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select
from test_identity import BASE, _client, actions, add_user, bearer, csrf, login, make_token
from test_library import jpeg, png, text, upload

from banyan import audit, media
from banyan.db.base import Database
from banyan.models import Material
from banyan.platforms.registry import CROP_PRESETS, PLATFORMS
from banyan.services import materials as material_service


@pytest.fixture
def client(db: Database, tmp_path: Path) -> Iterator[TestClient]:
    add_user(db, "ana")
    with _client(db, tmp_path) as c:
        login(c, "ana")
        yield c


def striped_horizontal_png(width: int = 1200, height: int = 600) -> bytes:
    """Three vertical bands: left RED, middle GREEN, right BLUE."""
    img = Image.new("RGB", (width, height), (0, 255, 0))
    third = width // 3
    img.paste(Image.new("RGB", (third, height), (255, 0, 0)), (0, 0))
    img.paste(Image.new("RGB", (width - 2 * third, height), (0, 0, 255)), (2 * third, 0))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def striped_vertical_png(width: int = 600, height: int = 1200) -> bytes:
    """Two horizontal halves: top RED, bottom BLUE."""
    img = Image.new("RGB", (width, height), (255, 0, 0))
    img.paste(Image.new("RGB", (width, height // 2), (0, 0, 255)), (0, height // 2))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def exif_rotated_jpeg() -> bytes:
    """Raw 800x400 image (left RED, right BLUE) with EXIF Orientation=6 (90 deg CW).

    When displayed upright (400x800), the top half is RED and the bottom half is BLUE.
    """
    img = Image.new("RGB", (800, 400), (255, 0, 0))
    img.paste(Image.new("RGB", (400, 400), (0, 0, 255)), (400, 0))
    exif = Image.Exif()
    exif[274] = 6  # Orientation: rotate 90 deg CW
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=98, exif=exif.tobytes())
    return buf.getvalue()


def animated_gif() -> bytes:
    f1 = Image.new("RGB", (60, 60), "red")
    f2 = Image.new("RGB", (60, 60), "blue")
    buf = io.BytesIO()
    f1.save(buf, "GIF", save_all=True, append_images=[f2], duration=100, loop=0)
    return buf.getvalue()


def static_gif() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (60, 60), "green").save(buf, "GIF")
    return buf.getvalue()


def animated_webp() -> bytes:
    f1 = Image.new("RGB", (60, 60), "red")
    f2 = Image.new("RGB", (60, 60), "blue")
    buf = io.BytesIO()
    f1.save(buf, "WEBP", save_all=True, append_images=[f2], duration=100, loop=0)
    return buf.getvalue()


def crop(client: TestClient, material_id: str, body: dict[str, Any]) -> Any:
    return client.post(f"/api/v1/materials/{material_id}/crop", json=body, headers=csrf(client))


# --- presets -------------------------------------------------------------------------------------


def test_crop_presets_endpoint_and_registry_alignment(client: TestClient, db: Database) -> None:
    resp = client.get("/api/v1/materials/crop-presets")
    assert resp.status_code == 200
    presets = resp.json()
    codes = {p["code"] for p in presets}
    assert codes == set(CROP_PRESETS)
    assert {
        "xiaohongshu_3_4",
        "xiaohongshu_1_1",
        "bilibili_16_9",
        "bilibili_4_3",
        "x_16_9",
        "x_1_1",
        "zhihu_16_9",
    } <= codes

    for p in presets:
        cap = PLATFORMS[p["platform_code"]]
        assert set(p["content_types"]) <= set(cap.content_types)
        assert p["ratio"] == f"{p['ratio_width']}:{p['ratio_height']}"

    xhs = client.get("/api/v1/materials/crop-presets", params={"platform": "xiaohongshu"}).json()
    assert [p["code"] for p in xhs] == ["xiaohongshu_3_4", "xiaohongshu_1_1"]

    unknown = client.get("/api/v1/materials/crop-presets", params={"platform": "myspace"})
    assert unknown.status_code == 422 and unknown.json()["error"]["code"] == "UNKNOWN_PLATFORM"

    # Also exposed per platform on /api/v1/platforms.
    platforms = {p["code"]: p for p in client.get("/api/v1/platforms").json()}
    assert [p["code"] for p in platforms["bilibili"]["crop_presets"]] == ["bilibili_16_9", "bilibili_4_3"]
    assert [p["code"] for p in platforms["zhihu"]["crop_presets"]] == ["zhihu_16_9"]


# --- preset & focal crops ------------------------------------------------------------------------


def test_preset_crop_center_and_focal_points(client: TestClient, db: Database) -> None:
    source = upload(
        client,
        "banner.png",
        striped_horizontal_png(1200, 600),
        tags="封面, #AI",
        license="licensed",
        license_expires_on="2028-01-01",
        source_url="https://example.com/photo",
    ).json()["material"]

    center_res = crop(client, source["id"], {"preset": "xiaohongshu_3_4"})
    assert center_res.status_code == 201, center_res.text
    payload = center_res.json()
    assert payload["deduplicated"] is False
    derived = payload["material"]

    assert (derived["kind"], derived["mime"], derived["width"], derived["height"]) == (
        "image",
        "image/png",
        450,
        600,
    )
    assert derived["title"] == "banner (3:4)"
    assert derived["tags"] == ["封面", "AI"]
    assert derived["license"] == "licensed"
    assert derived["license_expires_on"] == "2028-01-01"
    assert derived["source_url"] == "https://example.com/photo"
    assert derived["source_material_id"] == source["id"]
    assert derived["sha256"] != source["sha256"]
    assert derived["has_file"] is True and derived["has_thumbnail"] is True
    assert derived["crop_meta"] == {
        "mode": "preset",
        "preset": "xiaohongshu_3_4",
        "platform": "xiaohongshu",
        "ratio": "3:4",
        "box": {"x": 375, "y": 0, "width": 450, "height": 600},
        "source_width": 1200,
        "source_height": 600,
        "focal": {"x": 0.5, "y": 0.5},
    }

    # Downloaded file matches recorded sha256, size_bytes, dimensions and center GREEN pixels.
    file_res = client.get(f"/api/v1/materials/{derived['id']}/file")
    assert file_res.status_code == 200
    assert len(file_res.content) == derived["size_bytes"]
    assert hashlib.sha256(file_res.content).hexdigest() == derived["sha256"]
    with Image.open(io.BytesIO(file_res.content)) as img:
        assert img.size == (450, 600)
        assert img.getpixel((225, 300)) == (0, 255, 0)

    thumb_res = client.get(f"/api/v1/materials/{derived['id']}/file", params={"variant": "thumb"})
    assert thumb_res.status_code == 200 and thumb_res.headers["content-type"] == "image/webp"
    with Image.open(io.BytesIO(thumb_res.content)) as thumb:
        assert max(thumb.size) == 512

    # Left focal -> box starts at x=0 (RED band).
    left = crop(
        client,
        source["id"],
        {"preset": "xiaohongshu_3_4", "focal_x": 0.0, "title": "左裁切", "tags": ["小红书"]},
    ).json()["material"]
    assert left["title"] == "左裁切"
    assert left["tags"] == ["小红书"]
    assert left["crop_meta"]["box"]["x"] == 0
    left_bytes = client.get(f"/api/v1/materials/{left['id']}/file").content
    with Image.open(io.BytesIO(left_bytes)) as img:
        assert img.getpixel((50, 300)) == (255, 0, 0)

    # Right focal -> box anchored at right edge x=750 (BLUE band).
    right = crop(client, source["id"], {"preset": "xiaohongshu_3_4", "focal_x": 1.0, "tags": []}).json()[
        "material"
    ]
    assert right["tags"] == []
    assert right["crop_meta"]["box"]["x"] == 750
    right_bytes = client.get(f"/api/v1/materials/{right['id']}/file").content
    with Image.open(io.BytesIO(right_bytes)) as img:
        assert img.getpixel((400, 300)) == (0, 0, 255)

    assert "material.cropped" in actions(db)


def test_vertical_focal_crop_on_tall_image(client: TestClient) -> None:
    source = upload(client, "tall.png", striped_vertical_png(600, 1200)).json()["material"]

    top_crop = crop(client, source["id"], {"preset": "bilibili_16_9", "focal_y": 0.0}).json()["material"]
    assert top_crop["width"] == 600 and top_crop["height"] == 338
    assert top_crop["crop_meta"]["box"]["y"] == 0
    with Image.open(io.BytesIO(client.get(f"/api/v1/materials/{top_crop['id']}/file").content)) as img:
        assert img.getpixel((300, 100)) == (255, 0, 0)

    bottom_crop = crop(client, source["id"], {"preset": "bilibili_16_9", "focal_y": 1.0}).json()["material"]
    assert bottom_crop["crop_meta"]["box"]["y"] == 1200 - 338
    with Image.open(io.BytesIO(client.get(f"/api/v1/materials/{bottom_crop['id']}/file").content)) as img:
        assert img.getpixel((300, 100)) == (0, 0, 255)


# --- custom ratio & explicit boxes ---------------------------------------------------------------


def test_custom_ratio_and_explicit_pixel_and_normalized_boxes(client: TestClient) -> None:
    source = upload(client, "photo.png", striped_horizontal_png(900, 600)).json()["material"]

    # Custom ratio without preset, with optional platform tag.
    ratio_res = crop(client, source["id"], {"ratio": "4:5", "platform": "xiaohongshu"})
    assert ratio_res.status_code == 201
    m = ratio_res.json()["material"]
    assert (m["width"], m["height"]) == (480, 600)
    assert m["crop_meta"] == {
        "mode": "ratio",
        "preset": None,
        "platform": "xiaohongshu",
        "ratio": "4:5",
        "box": {"x": 210, "y": 0, "width": 480, "height": 600},
        "source_width": 900,
        "source_height": 600,
        "focal": {"x": 0.5, "y": 0.5},
    }

    # Explicit pixel box in the left RED band.
    px_res = crop(
        client,
        source["id"],
        {"box": {"x": 20, "y": 40, "width": 200, "height": 150, "unit": "px"}},
    )
    assert px_res.status_code == 201
    px = px_res.json()["material"]
    assert (px["width"], px["height"], px["title"]) == (200, 150, "photo (200x150)")
    assert px["crop_meta"] == {
        "mode": "box",
        "preset": None,
        "platform": None,
        "ratio": None,
        "box": {"x": 20, "y": 40, "width": 200, "height": 150},
        "source_width": 900,
        "source_height": 600,
        "focal": None,
    }
    with Image.open(io.BytesIO(client.get(f"/api/v1/materials/{px['id']}/file").content)) as img:
        assert img.size == (200, 150)
        assert img.getpixel((100, 75)) == (255, 0, 0)

    # Explicit normalized box paired with preset provenance metadata (as an interactive UI sends).
    norm_res = crop(
        client,
        source["id"],
        {
            "preset": "x_1_1",
            "box": {"x": 0.5, "y": 0.25, "width": 0.3, "height": 0.5, "unit": "normalized"},
        },
    )
    assert norm_res.status_code == 201
    norm = norm_res.json()["material"]
    assert (norm["width"], norm["height"]) == (270, 300)
    assert norm["crop_meta"] == {
        "mode": "box",
        "preset": "x_1_1",
        "platform": "x",
        "ratio": "1:1",
        "box": {"x": 450, "y": 150, "width": 270, "height": 300},
        "source_width": 900,
        "source_height": 600,
        "focal": None,
    }


# --- format conversion & transparency ------------------------------------------------------------


def test_output_format_conversion_and_alpha_compositing(client: TestClient) -> None:
    rgba = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    rgba.paste(Image.new("RGBA", (100, 200), (20, 180, 90, 255)), (100, 0))
    buf = io.BytesIO()
    rgba.save(buf, "PNG")
    source = upload(client, "alpha.png", buf.getvalue()).json()["material"]

    as_jpg = crop(
        client,
        source["id"],
        {"box": {"x": 0, "y": 0, "width": 200, "height": 100}, "output_format": "jpeg"},
    ).json()["material"]
    assert as_jpg["mime"] == "image/jpeg"
    with Image.open(io.BytesIO(client.get(f"/api/v1/materials/{as_jpg['id']}/file").content)) as img:
        assert img.format == "JPEG" and img.mode == "RGB"
        # Transparent left half flattened onto white, not black.
        r, g, b = img.getpixel((20, 50))
        assert (r, g, b) == (255, 255, 255)

    as_webp = crop(
        client,
        source["id"],
        {"box": {"x": 0, "y": 0, "width": 200, "height": 100}, "output_format": "webp"},
    ).json()["material"]
    assert as_webp["mime"] == "image/webp"
    with Image.open(io.BytesIO(client.get(f"/api/v1/materials/{as_webp['id']}/file").content)) as img:
        assert img.format == "WEBP" and img.mode == "RGBA"
        assert img.getpixel((20, 50))[3] == 0  # transparency preserved in WebP


# --- EXIF orientation ----------------------------------------------------------------------------


def test_exif_orientation_is_applied_before_cropping(client: TestClient) -> None:
    source = upload(client, "rotated.jpg", exif_rotated_jpeg()).json()["material"]
    assert (source["width"], source["height"]) == (400, 800)

    top_square = crop(client, source["id"], {"preset": "x_1_1", "focal_y": 0.0})
    assert top_square.status_code == 201, top_square.text
    m = top_square.json()["material"]
    assert (m["width"], m["height"]) == (400, 400)
    assert m["crop_meta"]["source_width"] == 400
    assert m["crop_meta"]["source_height"] == 800
    assert m["crop_meta"]["box"] == {"x": 0, "y": 0, "width": 400, "height": 400}

    raw = client.get(f"/api/v1/materials/{m['id']}/file").content
    with Image.open(io.BytesIO(raw)) as img:
        assert img.size == (400, 400)
        # Orientation tag stripped: re-opening without exif_transpose is already upright.
        assert img.getexif().get(274) is None
        r, g, b = img.getpixel((200, 200))
        assert r > 220 and g < 30 and b < 30  # upright top half is RED


# --- provenance filter, dedupe, chaining, source deletion ----------------------------------------


def test_provenance_listing_filter_dedupe_and_chaining(client: TestClient, tmp_path: Path) -> None:
    s1 = upload(client, "one.png", striped_horizontal_png(800, 600)).json()["material"]
    s2 = upload(client, "two.png", png(400, 400, "purple")).json()["material"]

    c1 = crop(client, s1["id"], {"preset": "xiaohongshu_3_4"})
    assert c1.status_code == 201 and c1.json()["deduplicated"] is False
    c1_m = c1.json()["material"]

    # Same crop again deduplicates cleanly (200) without leaving orphan files.
    again = crop(client, s1["id"], {"preset": "xiaohongshu_3_4"})
    assert again.status_code == 200
    assert again.json() == {"material": c1_m, "deduplicated": True}
    assert len(list((tmp_path / "media").rglob("orig.*"))) == 3  # s1, s2, c1 only

    # Chained crop from c1 works and points at c1.
    c2 = crop(client, c1_m["id"], {"preset": "x_1_1"}).json()["material"]
    assert c2["source_material_id"] == c1_m["id"]

    # Filter by source_material_id.
    children_of_s1 = client.get("/api/v1/materials", params={"source_material_id": s1["id"]}).json()
    assert children_of_s1["total"] == 1 and children_of_s1["items"][0]["id"] == c1_m["id"]
    assert children_of_s1["items"][0]["crop_meta"]["preset"] == "xiaohongshu_3_4"

    children_of_s2 = client.get("/api/v1/materials", params={"source_material_id": s2["id"]}).json()
    assert children_of_s2["total"] == 0

    # Detail query exposes provenance.
    detail = client.get(f"/api/v1/materials/{c1_m['id']}").json()
    assert detail["source_material_id"] == s1["id"]
    assert detail["crop_meta"]["platform"] == "xiaohongshu"


def test_deleting_source_preserves_derived_material_and_file(client: TestClient, db: Database) -> None:
    source = upload(client, "orig.png", striped_horizontal_png(1200, 600)).json()["material"]
    derived = crop(client, source["id"], {"preset": "xiaohongshu_3_4"}).json()["material"]
    expected_bytes = client.get(f"/api/v1/materials/{derived['id']}/file").content

    assert client.delete(f"/api/v1/materials/{source['id']}", headers=csrf(client)).status_code == 204
    assert client.get(f"/api/v1/materials/{source['id']}").status_code == 404
    assert crop(client, source["id"], {"preset": "x_1_1"}).status_code == 404

    # Derived material stays intact, source_material_id cleared, crop_meta and file preserved.
    fetched = client.get(f"/api/v1/materials/{derived['id']}")
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["source_material_id"] is None
    assert body["crop_meta"]["preset"] == "xiaohongshu_3_4"
    assert client.get(f"/api/v1/materials/{derived['id']}/file").content == expected_bytes
    assert (
        client.get(f"/api/v1/materials/{derived['id']}/file", params={"variant": "thumb"}).status_code == 200
    )

    # Filtering by deleted source returns nothing, while unfiltered list still shows derived.
    assert client.get("/api/v1/materials", params={"source_material_id": source["id"]}).json()["total"] == 0
    assert [m["id"] for m in client.get("/api/v1/materials").json()["items"]] == [derived["id"]]


def test_db_level_on_delete_set_null_preserves_derived_row(client: TestClient, db: Database) -> None:
    source = upload(client, "parent.png", png(800, 600, "navy")).json()["material"]
    derived = crop(client, source["id"], {"preset": "x_1_1"}).json()["material"]
    src_uuid, drv_uuid = uuid.UUID(source["id"]), uuid.UUID(derived["id"])

    with db.session() as session:
        session.execute(delete(Material).where(Material.id == src_uuid))
        session.commit()

    with db.read_session() as session:
        row = session.scalar(select(Material).where(Material.id == drv_uuid))
        assert row is not None
        assert row.source_material_id is None
        assert row.crop_meta is not None and row.crop_meta["preset"] == "x_1_1"


def test_cropped_material_passes_platform_ratio_validation(client: TestClient) -> None:
    h = csrf(client)
    wide = upload(client, "wide.png", png(1600, 900, "teal")).json()["material"]
    content = client.post(
        "/api/v1/contents",
        json={"title": "Test", "content_type": "dynamic", "platforms": ["xiaohongshu"]},
        headers=h,
    ).json()

    # Wide 16:9 image triggers a media_ratio warning on Xiaohongshu.
    before = client.put(
        f"/api/v1/contents/{content['id']}/variants/xiaohongshu",
        json={
            "title": "标题",
            "body": "正文",
            "media": [{"material_id": wide["id"], "role": "inline"}],
        },
        headers={**h, "If-Match": "0"},
    ).json()
    assert any(i["rule"] == "media_ratio" for i in before["validation"]["issues"])

    # Cropping to xiaohongshu_3_4 satisfies the platform ratio check with zero warnings.
    cropped = crop(client, wide["id"], {"preset": "xiaohongshu_3_4"}).json()["material"]
    after = client.put(
        f"/api/v1/contents/{content['id']}/variants/xiaohongshu",
        json={
            "title": "标题",
            "body": "正文",
            "media": [{"material_id": cropped["id"], "role": "inline"}],
        },
        headers={**h, "If-Match": str(before["version"])},
    ).json()
    assert after["validation"]["ok"] is True
    assert after["validation"]["issues"] == []


# --- errors, auth, isolation ---------------------------------------------------------------------


def test_crop_rejects_non_images_and_unsupported_formats(client: TestClient) -> None:
    note = text(client, kind="note", title="n", body="hello").json()
    pdf = upload(client, "doc.pdf", b"%PDF-1.7\n%...\n").json()["material"]
    clip = upload(client, "clip.mp4", b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2").json()["material"]
    song = upload(client, "song.mp3", b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 32).json()["material"]

    for non_img in (note, pdf, clip, song):
        res = crop(client, non_img["id"], {"preset": "x_1_1"})
        assert res.status_code == 422 and res.json()["error"]["code"] == "NOT_AN_IMAGE"

    for name, data in (
        ("anim.gif", animated_gif()),
        ("still.gif", static_gif()),
        ("anim.webp", animated_webp()),
    ):
        m = upload(client, name, data).json()["material"]
        res = crop(client, m["id"], {"preset": "x_1_1"})
        assert res.status_code == 422 and res.json()["error"]["code"] == "UNSUPPORTED_IMAGE_FORMAT"


def test_crop_rejects_corrupt_oversized_and_missing_files(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = upload(client, "good.png", png(100, 100, "coral")).json()["material"]

    # Oversized pixel count protection.
    monkeypatch.setattr(media, "MAX_PIXELS", 5000)
    too_big = crop(client, source["id"], {"preset": "x_1_1"})
    assert too_big.status_code == 422 and too_big.json()["error"]["code"] == "IMAGE_TOO_LARGE"
    monkeypatch.undo()

    # Corrupt file on disk.
    orig_files = list((tmp_path / "media").rglob("orig.png"))
    assert len(orig_files) == 1
    orig_path = orig_files[0]
    raw = orig_path.read_bytes()
    orig_path.write_bytes(raw[: len(raw) // 3])
    corrupt = crop(client, source["id"], {"preset": "x_1_1"})
    assert corrupt.status_code == 422 and corrupt.json()["error"]["code"] == "INVALID_IMAGE"
    assert len(list((tmp_path / "media").rglob("orig.*"))) == 1  # no orphan created

    # Missing file on disk.
    orig_path.unlink()
    missing = crop(client, source["id"], {"preset": "x_1_1"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"


def test_crop_rejects_output_over_max_upload_limit(db: Database, tmp_path: Path) -> None:
    add_user(db, "ana")
    with _client(db, tmp_path, max_upload_mb=1) as client:
        login(client, "ana")
        # Upload a small JPEG, then attempt to crop with a tiny max_bytes cap via monkeypatch.
        source = upload(client, "pic.jpg", jpeg(200, 200)).json()["material"]
        orig_crop = media.crop_image

        def tight_limit(*args: Any, **kwargs: Any) -> media.CroppedFile:
            kwargs["max_bytes"] = 64
            return orig_crop(*args, **kwargs)

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(media, "crop_image", tight_limit)
            res = crop(client, source["id"], {"preset": "x_1_1"})
        assert res.status_code == 413 and res.json()["error"]["code"] == "FILE_TOO_LARGE"
        assert len(list((tmp_path / "media").rglob("orig.*"))) == 1


@pytest.mark.parametrize(
    ("body", "expected_code"),
    [
        ({}, "INVALID_CROP_REQUEST"),
        ({"platform": "xiaohongshu"}, "INVALID_CROP_REQUEST"),
        ({"preset": "tiktok_9_16"}, "UNKNOWN_PRESET"),
        ({"ratio": "3:4", "platform": "myspace"}, "UNKNOWN_PLATFORM"),
        ({"ratio": "wide"}, "INVALID_RATIO"),
        ({"ratio": "0:4"}, "INVALID_RATIO"),
        ({"preset": "xiaohongshu_3_4", "platform": "x"}, "INVALID_CROP_REQUEST"),
        ({"preset": "xiaohongshu_3_4", "ratio": "16:9"}, "INVALID_CROP_REQUEST"),
        ({"box": {"x": 0, "y": 0, "width": 50, "height": 50}, "focal_x": 0.5}, "INVALID_CROP_REQUEST"),
        ({"box": {"x": 0, "y": 0, "width": 101, "height": 50, "unit": "px"}}, "INVALID_CROP_BOX"),
        ({"box": {"x": 60, "y": 0, "width": 50, "height": 50, "unit": "px"}}, "INVALID_CROP_BOX"),
        ({"box": {"x": 0, "y": 80, "width": 50, "height": 25, "unit": "px"}}, "INVALID_CROP_BOX"),
        (
            {"box": {"x": 0.5, "y": 0.0, "width": 0.6, "height": 0.5, "unit": "normalized"}},
            "INVALID_CROP_BOX",
        ),
        (
            {"box": {"x": 0.0, "y": 0.0, "width": 0.001, "height": 0.5, "unit": "normalized"}},
            "INVALID_CROP_BOX",
        ),
        ({"ratio": "1000:1"}, "INVALID_CROP_BOX"),
        ({"box": {"x": -1, "y": 0, "width": 50, "height": 50}}, "INVALID_REQUEST"),
        ({"preset": "x_1_1", "focal_x": 1.5}, "INVALID_REQUEST"),
        ({"preset": "x_1_1", "output_format": "bmp"}, "INVALID_REQUEST"),
    ],
)
def test_crop_request_validation_errors(client: TestClient, body: dict[str, Any], expected_code: str) -> None:
    source = upload(client, "sq.png", png(100, 100, "gold")).json()["material"]
    res = crop(client, source["id"], body)
    assert res.status_code == 422 and res.json()["error"]["code"] == expected_code


def test_crop_auth_csrf_scopes_and_ownership(db: Database, tmp_path: Path) -> None:
    add_user(db, "ana")
    add_user(db, "bob")
    with _client(db, tmp_path) as ana, _client(db, tmp_path) as bob:
        login(ana, "ana")
        login(bob, "bob")
        source = upload(ana, "mine.png", png(200, 200, "teal")).json()["material"]

        # Missing CSRF header on cookie session.
        no_csrf = ana.post(f"/api/v1/materials/{source['id']}/crop", json={"preset": "x_1_1"})
        assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "CSRF_FAILED"

        # Another user cannot crop or filter ana's material.
        assert crop(bob, source["id"], {"preset": "x_1_1"}).status_code == 404
        assert bob.get("/api/v1/materials", params={"source_material_id": source["id"]}).json()["total"] == 0

        read_token = make_token(ana, ["read"])
        write_token = make_token(ana, ["read", "write"])

    with TestClient(ana.app, base_url=BASE) as agent:
        assert agent.get("/api/v1/materials/crop-presets").status_code == 401
        assert (
            agent.post(f"/api/v1/materials/{source['id']}/crop", json={"preset": "x_1_1"}).status_code == 401
        )
        assert agent.get("/api/v1/materials/crop-presets", headers=bearer(read_token)).status_code == 200
        denied = agent.post(
            f"/api/v1/materials/{source['id']}/crop",
            json={"preset": "x_1_1"},
            headers=bearer(read_token),
        )
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "FORBIDDEN"

        allowed = agent.post(
            f"/api/v1/materials/{source['id']}/crop",
            json={"preset": "xiaohongshu_3_4"},
            headers=bearer(write_token),
        )
        assert allowed.status_code == 201 and allowed.json()["material"]["source_material_id"] == source["id"]


# --- transaction lock safety & orphan cleanup ----------------------------------------------------


def test_no_write_lock_held_during_image_processing(
    client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prove image decoding/cropping runs outside any SQLite write transaction: a concurrent write
    transaction inside crop_image must commit cleanly without 'database is locked'."""
    source = upload(client, "lockcheck.png", png(400, 300, "olive")).json()["material"]
    orig_crop = media.crop_image
    concurrent_wrote = False

    def crop_while_another_writer_commits(*args: Any, **kwargs: Any) -> media.CroppedFile:
        nonlocal concurrent_wrote
        with db.session() as other:
            other.add(
                Material(
                    owner_id=uuid.UUID(
                        str(
                            other.scalar(
                                select(Material.owner_id).where(Material.id == uuid.UUID(source["id"]))
                            )
                        )
                    ),
                    kind="note",
                    title="concurrent write",
                    body="committed during crop",
                    license="original",
                )
            )
            other.commit()
            concurrent_wrote = True
        return orig_crop(*args, **kwargs)

    monkeypatch.setattr(media, "crop_image", crop_while_another_writer_commits)
    res = crop(client, source["id"], {"preset": "xiaohongshu_3_4"})
    assert res.status_code == 201, res.text
    assert concurrent_wrote is True


def test_orphan_files_cleaned_up_on_db_error_and_concurrent_source_delete(
    client: TestClient, db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = upload(client, "cleanup.png", png(400, 300, "maroon")).json()["material"]

    # 1) Simulate DB failure during Phase 3 commit -> derived folder must be removed.
    def fail_audit(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("simulated db failure")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(audit, "record", fail_audit)
        with pytest.raises(RuntimeError, match="simulated db failure"):
            crop(client, source["id"], {"preset": "xiaohongshu_3_4"})
    assert len(list((tmp_path / "media").rglob("orig.*"))) == 1

    # 2) Simulate sha256 race (IntegrityError) -> returns existing material & cleans up duplicate dir.
    first = crop(client, source["id"], {"preset": "xiaohongshu_3_4"}).json()["material"]
    orig_existing = material_service._existing
    calls = 0

    def hide_first_lookup(*args: Any, **kwargs: Any) -> Material | None:
        nonlocal calls
        calls += 1
        return None if calls == 1 else orig_existing(*args, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(material_service, "_existing", hide_first_lookup)
        raced = crop(client, source["id"], {"preset": "xiaohongshu_3_4"})
    assert raced.status_code == 200
    assert raced.json() == {"material": first, "deduplicated": True}
    assert len(list((tmp_path / "media").rglob("orig.*"))) == 2  # source + first only

    # 3) Simulate source deleted mid-crop (during Phase 2) -> 404 and no orphan files left.
    orig_crop = media.crop_image

    def delete_source_during_crop(*args: Any, **kwargs: Any) -> media.CroppedFile:
        result = orig_crop(*args, **kwargs)
        with db.session() as other:
            row = other.get_one(Material, uuid.UUID(source["id"]))
            row.deleted_at = row.created_at
            other.commit()
        return result

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(media, "crop_image", delete_source_during_crop)
        gone = crop(client, source["id"], {"preset": "x_1_1"})
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "NOT_FOUND"
    assert len(list((tmp_path / "media").rglob("orig.*"))) == 2  # no orphan from failed crop
