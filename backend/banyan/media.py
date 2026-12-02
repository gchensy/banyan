"""Media files on disk: type sniffing, metadata, thumbnails and storage (docs/07 §3, docs/11 §8).

The type a client declares is not trusted: every upload is identified from its own bytes, and
anything that is not on the whitelist is refused. Files live under
``$BANYAN_DATA_DIR/media/{id[:2]}/{id}/`` as ``orig.<ext>`` (and ``thumb.webp`` for images),
named by id, never by the uploaded file name.
"""

import codecs
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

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
