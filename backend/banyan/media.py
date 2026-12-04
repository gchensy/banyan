"""Media files on disk: type sniffing, metadata, thumbnails and storage (docs/07 §3, docs/11 §8).

The type a client declares is not trusted: every upload is identified from its own bytes, and
anything that is not on the whitelist is refused. Files live under
``$BANYAN_DATA_DIR/media/{id[:2]}/{id}/`` as ``orig.<ext>`` (and ``thumb.webp`` for images),
named by id, never by the uploaded file name.
"""

import codecs
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import ApiError

CHUNK = 1024 * 1024
THUMB_EDGE = 512
# Pillow refuses images above this many pixels (decompression bombs): 80 megapixels is far more
# than any platform accepts.
MAX_PIXELS = 80_000_000
FFPROBE_TIMEOUT_S = 20

Image.MAX_IMAGE_PIXELS = MAX_PIXELS

_PILLOW_FORMATS = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
    "GIF": ("image/gif", "gif"),
}

# Static raster formats supported for cropping (docs/07 §3.1).
_CROP_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}
_OUTPUT_FORMATS: dict[str, str] = {
    "jpeg": "JPEG",
    "png": "PNG",
    "webp": "WEBP",
}
_NORMALIZED_EPS = 1e-6


# MP4 major brands. HEIC / AVIF (heic, heix, mif1, msf1, avif, avis) fall through to 415: platforms
# do not take them, and converting them is not worth a dependency.
_MP4_BRANDS = frozenset(
    {
        b"isom",
        b"iso2",
        b"iso4",
        b"iso5",
        b"iso6",
        b"mp41",
        b"mp42",
        b"avc1",
        b"dash",
        b"M4V ",
        b"MSNV",
        b"3gp4",
        b"3gp5",
    }
)


@dataclass(frozen=True)
class Sniffed:
    kind: str  # image | video | audio | document
    mime: str
    ext: str


@dataclass(frozen=True)
class Probe:
    width: int | None = None
    height: int | None = None
    duration_s: int | None = None


@dataclass(frozen=True)
class Received:
    """An upload copied to a temporary file next to the media root, with its hash and size."""

    path: Path
    sha256: str
    size: int


@dataclass(frozen=True)
class PixelBox:
    """An integer pixel rectangle inside an EXIF-transposed (upright) image."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class CroppedFile:
    """A derived cropped image written to disk (orig.<ext> and thumb.webp), ready to commit."""

    material_id: uuid.UUID
    relative_path: Path
    mime: str
    ext: str
    sha256: str
    size_bytes: int
    width: int
    height: int
    source_width: int
    source_height: int
    box: PixelBox


def media_root(data_dir: Path) -> Path:
    return data_dir / "media"


def receive(stream: BinaryIO, data_dir: Path, max_bytes: int) -> Received:
    """Copy an upload to a temporary file, hashing it, and stop as soon as it is too large."""
    root = media_root(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    fd, name = tempfile.mkstemp(prefix=".upload-", dir=root)
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := stream.read(CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise ApiError(
                        413,
                        "FILE_TOO_LARGE",
                        "The file is larger than the upload limit",
                        {"max_bytes": max_bytes},
                    )
                digest.update(chunk)
                out.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    if size == 0:
        path.unlink(missing_ok=True)
        raise ApiError(422, "EMPTY_FILE", "The file is empty")
    return Received(path, digest.hexdigest(), size)


def _head(path: Path, n: int = 64) -> bytes:
    with path.open("rb") as handle:
        return handle.read(n)


def sniff(path: Path, filename: str = "") -> Sniffed:
    """Identify a file from its bytes. Raises 415 for anything not on the whitelist (no SVG, no HTML).
    The file name is only a hint for one thing bytes cannot tell: Markdown versus plain text."""
    try:
        with Image.open(path) as image:
            fmt, (width, height) = image.format, image.size
        if fmt in _PILLOW_FORMATS:
            # Pillow only refuses outright at twice its limit; probing and thumbnails decode the
            # whole image, so hold the line at the limit itself.
            if width * height > MAX_PIXELS:
                raise ApiError(422, "IMAGE_TOO_LARGE", "The image has too many pixels")
            mime, ext = _PILLOW_FORMATS[fmt]
            return Sniffed("image", mime, ext)
    except Image.DecompressionBombError as error:
        raise ApiError(422, "IMAGE_TOO_LARGE", "The image has too many pixels") from error
    except (UnidentifiedImageError, OSError):
        pass
    head = _head(path)
    if head[4:8] == b"ftyp":
        # ISO-BMFF is shared by MP4 and by HEIC / AVIF stills, so go by the major brand.
        brand = head[8:12]
        if brand in (b"M4A ", b"M4B "):
            return Sniffed("audio", "audio/mp4", "m4a")
        if brand == b"qt  ":
            return Sniffed("video", "video/quicktime", "mov")
        if brand in _MP4_BRANDS:
            return Sniffed("video", "video/mp4", "mp4")
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return Sniffed("video", "video/webm", "webm")
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return Sniffed("audio", "audio/mpeg", "mp3")
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return Sniffed("audio", "audio/wav", "wav")
    if head.startswith(b"OggS"):
        return Sniffed("audio", "audio/ogg", "ogg")
    if head.startswith(b"%PDF-"):
        return Sniffed("document", "application/pdf", "pdf")
    if _is_text(path):
        if filename.lower().endswith((".md", ".markdown")):
            return Sniffed("document", "text/markdown", "md")
        return Sniffed("document", "text/plain", "txt")
    raise ApiError(
        415,
        "UNSUPPORTED_MEDIA_TYPE",
        "Allowed: JPEG, PNG, WebP, GIF, MP4, MOV, WebM, MP3, M4A, WAV, OGG, PDF and plain text",
    )


def _is_text(path: Path, limit: int = 4 * CHUNK) -> bool:
    """UTF-8 text without NUL bytes and not markup a browser would render."""
    with path.open("rb") as handle:
        data = handle.read(limit)
    if b"\x00" in data:
        return False
    try:
        # Incremental, so a multi-byte character cut off at the read limit is not an error.
        text = codecs.getincrementaldecoder("utf-8")().decode(data, final=len(data) < limit)
    except UnicodeDecodeError:
        return False
    start = text.lstrip()[:100].lower()
    return not start.startswith(("<!doctype", "<html", "<svg", "<?xml", "<script"))


# What Pillow raises for a file whose header is fine but whose data is not (truncated, corrupt).
_DECODE_ERRORS = (OSError, ValueError, SyntaxError, EOFError)


def _invalid_image(error: Exception) -> ApiError:
    return ApiError(422, "INVALID_IMAGE", "The image could not be read; it may be damaged or cut off")


def probe_image(path: Path) -> Probe:
    try:
        with Image.open(path) as image:
            upright = ImageOps.exif_transpose(image)
            upright.load()
            return Probe(width=upright.width, height=upright.height)
    except _DECODE_ERRORS as error:
        raise _invalid_image(error) from error


def probe_av(path: Path) -> Probe:
    """Width, height and duration via ffprobe. Optional: without ffprobe the fields stay empty."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return Probe()
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
            capture_output=True,
            timeout=FFPROBE_TIMEOUT_S,
            check=True,
        )
        info = json.loads(result.stdout or b"{}")
    except (subprocess.SubprocessError, OSError, ValueError):
        return Probe()
    width = height = None
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "video" and stream.get("width"):
            width, height = int(stream["width"]), int(stream["height"])
            break
    duration = info.get("format", {}).get("duration")
    try:
        seconds = round(float(duration)) if duration is not None else None
    except ValueError:
        seconds = None
    return Probe(width=width, height=height, duration_s=seconds)


def relative_dir(material_id: uuid.UUID) -> Path:
    hexid = material_id.hex
    return Path("media") / hexid[:2] / hexid


def place(received: Received, data_dir: Path, material_id: uuid.UUID, sniffed: Sniffed) -> Path:
    """Move the upload to its final place and return its path relative to the data directory."""
    folder = data_dir / relative_dir(material_id)
    folder.mkdir(parents=True, exist_ok=True)
    relative = relative_dir(material_id) / f"orig.{sniffed.ext}"
    os.replace(received.path, data_dir / relative)
    return relative


def make_thumbnail(data_dir: Path, relative: Path) -> None:
    source = data_dir / relative
    try:
        with Image.open(source) as image:
            upright = ImageOps.exif_transpose(image)
            upright.thumbnail((THUMB_EDGE, THUMB_EDGE))
            if upright.mode not in ("RGB", "RGBA"):
                upright = upright.convert("RGBA" if "transparency" in upright.info else "RGB")
            upright.save(source.with_name("thumb.webp"), "WEBP", quality=82)
    except _DECODE_ERRORS as error:
        raise _invalid_image(error) from error


def remove_dir(data_dir: Path, material_id: uuid.UUID) -> None:
    shutil.rmtree(data_dir / relative_dir(material_id), ignore_errors=True)


def resolve(data_dir: Path, relative: str) -> Path:
    """Absolute path of a stored file; refuses anything that would leave the media directory."""
    root = media_root(data_dir).resolve()
    path = (data_dir / relative).resolve()
    if root not in path.parents:
        raise ApiError(404, "NOT_FOUND", "File not found")
    return path


def compute_ratio_box(
    source_w: int,
    source_h: int,
    ratio_w: int,
    ratio_h: int,
    *,
    focal_x: float = 0.5,
    focal_y: float = 0.5,
) -> PixelBox:
    """Largest rectangle inside ``source_w x source_h`` matching ``ratio_w:ratio_h``, anchored at
    ``(focal_x, focal_y)`` in ``[0, 1]`` and clamped inside the image bounds."""
    if source_w < 1 or source_h < 1 or ratio_w < 1 or ratio_h < 1:
        raise ApiError(422, "INVALID_CROP_BOX", "Crop dimensions must be positive")
    if not (
        math.isfinite(focal_x) and math.isfinite(focal_y) and 0.0 <= focal_x <= 1.0 and 0.0 <= focal_y <= 1.0
    ):
        raise ApiError(422, "INVALID_CROP_REQUEST", "Focal coordinates must be between 0 and 1")
    if source_w * ratio_h > source_h * ratio_w:
        crop_h = source_h
        crop_w = round(source_h * ratio_w / ratio_h)
        if crop_w < 1:
            raise ApiError(422, "INVALID_CROP_BOX", "The requested ratio produces an empty crop region")
        crop_w = min(source_w, crop_w)
        left = max(0, min(source_w - crop_w, round(focal_x * source_w - crop_w / 2)))
        top = 0
    else:
        crop_w = source_w
        crop_h = round(source_w * ratio_h / ratio_w)
        if crop_h < 1:
            raise ApiError(422, "INVALID_CROP_BOX", "The requested ratio produces an empty crop region")
        crop_h = min(source_h, crop_h)
        left = 0
        top = max(0, min(source_h - crop_h, round(focal_y * source_h - crop_h / 2)))
    return PixelBox(left, top, crop_w, crop_h)


def resolve_explicit_box(
    source_w: int,
    source_h: int,
    *,
    x: float,
    y: float,
    width: float,
    height: float,
    unit: str,
) -> PixelBox:
    """Validate an explicit ``px`` or ``normalized`` box against upright source dimensions."""
    if not all(math.isfinite(v) for v in (x, y, width, height)):
        raise ApiError(422, "INVALID_CROP_BOX", "Crop box coordinates must be finite numbers")
    if x < 0 or y < 0 or width <= 0 or height <= 0:
        raise ApiError(
            422, "INVALID_CROP_BOX", "Crop box coordinates must be non-negative with positive size"
        )
    if unit == "px":
        if x + width > source_w or y + height > source_h:
            raise ApiError(
                422,
                "INVALID_CROP_BOX",
                "Crop box exceeds image bounds",
                {"source_width": source_w, "source_height": source_h},
            )
        left, top = round(x), round(y)
        right, bottom = round(x + width), round(y + height)
    elif unit == "normalized":
        if x > 1.0 or y > 1.0 or x + width > 1.0 + _NORMALIZED_EPS or y + height > 1.0 + _NORMALIZED_EPS:
            raise ApiError(
                422,
                "INVALID_CROP_BOX",
                "Normalized crop box must stay within [0, 1]",
                {"source_width": source_w, "source_height": source_h},
            )
        left, top = round(x * source_w), round(y * source_h)
        right = min(source_w, round((x + width) * source_w))
        bottom = min(source_h, round((y + height) * source_h))
    else:
        raise ApiError(422, "INVALID_CROP_BOX", "Crop box unit must be 'px' or 'normalized'")
    crop_w, crop_h = right - left, bottom - top
    if left < 0 or top < 0 or right > source_w or bottom > source_h or crop_w < 1 or crop_h < 1:
        raise ApiError(
            422,
            "INVALID_CROP_BOX",
            "Crop box resolves to an empty or out-of-bounds region",
            {"source_width": source_w, "source_height": source_h},
        )
    return PixelBox(left, top, crop_w, crop_h)


def _prepare_for_format(image: Image.Image, target_fmt: str) -> Image.Image:
    """Normalise colour mode for the target encoder; flatten transparency onto white for JPEG."""
    has_alpha = "A" in image.mode or "transparency" in image.info
    if target_fmt == "JPEG":
        if has_alpha:
            rgba = image.convert("RGBA")
            canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            return Image.alpha_composite(canvas, rgba).convert("RGB")
        return image.convert("RGB") if image.mode != "RGB" else image
    if image.mode not in ("RGB", "RGBA"):
        return image.convert("RGBA" if has_alpha else "RGB")
    return image


def _hash_and_check_size(path: Path, max_bytes: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            size += len(chunk)
            if size > max_bytes:
                raise ApiError(
                    413,
                    "FILE_TOO_LARGE",
                    "The cropped image exceeds the upload size limit",
                    {"max_bytes": max_bytes},
                )
            digest.update(chunk)
    return digest.hexdigest(), size


def crop_image(
    source_path: Path,
    data_dir: Path,
    material_id: uuid.UUID,
    *,
    max_bytes: int,
    ratio: tuple[int, int] | None = None,
    focal_x: float = 0.5,
    focal_y: float = 0.5,
    box: tuple[float, float, float, float, str] | None = None,
    output_format: str | None = None,
) -> CroppedFile:
    """Decode a static raster image, apply EXIF orientation, crop, write ``orig.<ext>`` +
    ``thumb.webp`` under ``material_id`` and return metadata. Cleans up its directory on error."""
    if not source_path.is_file():
        raise ApiError(404, "NOT_FOUND", "Source image file not found")
    try:
        with Image.open(source_path) as image:
            fmt = image.format
            if fmt not in _CROP_FORMATS:
                raise ApiError(
                    422,
                    "UNSUPPORTED_IMAGE_FORMAT",
                    "Only static JPEG, PNG and WebP images can be cropped",
                )
            if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) > 1:
                raise ApiError(422, "UNSUPPORTED_IMAGE_FORMAT", "Animated images cannot be cropped")
            if image.width * image.height > MAX_PIXELS:
                raise ApiError(422, "IMAGE_TOO_LARGE", "The image has too many pixels")
            upright = ImageOps.exif_transpose(image)
            upright.load()
            if upright.width * upright.height > MAX_PIXELS:
                raise ApiError(422, "IMAGE_TOO_LARGE", "The image has too many pixels")
            source_w, source_h = upright.width, upright.height
            icc_profile = upright.info.get("icc_profile")
            if box is not None:
                bx, by, bw, bh, unit = box
                pixel_box = resolve_explicit_box(
                    source_w, source_h, x=bx, y=by, width=bw, height=bh, unit=unit
                )
            elif ratio is not None:
                pixel_box = compute_ratio_box(
                    source_w, source_h, ratio[0], ratio[1], focal_x=focal_x, focal_y=focal_y
                )
            else:
                raise ApiError(422, "INVALID_CROP_REQUEST", "Provide preset, ratio, or box")
            cropped = upright.crop(
                (pixel_box.x, pixel_box.y, pixel_box.x + pixel_box.width, pixel_box.y + pixel_box.height)
            )
            # Load the crop into memory so the source file handle closes before we write to disk.
            cropped.load()
    except ApiError:
        raise
    except Image.DecompressionBombError as error:
        raise ApiError(422, "IMAGE_TOO_LARGE", "The image has too many pixels") from error
    except (UnidentifiedImageError, *_DECODE_ERRORS) as error:
        raise _invalid_image(error) from error

    if output_format is not None:
        if output_format not in _OUTPUT_FORMATS:
            raise ApiError(422, "UNSUPPORTED_IMAGE_FORMAT", "Output format must be jpeg, png, or webp")
        target_fmt = _OUTPUT_FORMATS[output_format]
    else:
        target_fmt = fmt
    mime, ext = _CROP_FORMATS[target_fmt]

    folder = data_dir / relative_dir(material_id)
    folder.mkdir(parents=True, exist_ok=True)
    relative = relative_dir(material_id) / f"orig.{ext}"
    dest = data_dir / relative
    try:
        prepared = _prepare_for_format(cropped, target_fmt)
        save_kwargs: dict[str, Any] = {}
        if isinstance(icc_profile, bytes):
            save_kwargs["icc_profile"] = icc_profile
        if target_fmt == "JPEG":
            save_kwargs.update(quality=92, optimize=True)
        elif target_fmt == "PNG":
            save_kwargs.update(optimize=True)
        elif target_fmt == "WEBP":
            save_kwargs.update(quality=90)
        prepared.save(dest, format=target_fmt, **save_kwargs)
        sha256, size_bytes = _hash_and_check_size(dest, max_bytes)
        thumb = prepared.copy()
        thumb.thumbnail((THUMB_EDGE, THUMB_EDGE))
        if thumb.mode not in ("RGB", "RGBA"):
            thumb = thumb.convert("RGBA" if ("A" in thumb.mode or "transparency" in thumb.info) else "RGB")
        thumb.save(dest.with_name("thumb.webp"), "WEBP", quality=82)
    except BaseException:
        remove_dir(data_dir, material_id)
        raise

    return CroppedFile(
        material_id=material_id,
        relative_path=relative,
        mime=mime,
        ext=ext,
        sha256=sha256,
        size_bytes=size_bytes,
        width=pixel_box.width,
        height=pixel_box.height,
        source_width=source_w,
        source_height=source_h,
        box=pixel_box,
    )
