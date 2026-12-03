"""The exported web UI, served by the API process on the same port (docs/10 §10, docs/13 §3.1).

``web/out`` is a static export with a single page: ``index.html`` answers every UI path and the
route table in the browser picks the screen. The rules, from the deep-link spike:

* a file that exists is served as that file;
* ``GET``/``HEAD`` on any other path falls back to ``index.html`` (200), unless it names a static
  asset (``.js``, ``.ico``, ``.txt``…): a deep link may end in a dot (``/accounts/ana.smith``), a
  missing ``/favicon.ico`` should not come back as HTML;
* nothing falls back under ``/api`` or ``/mcp`` (an unknown API path keeps the API's JSON 404), nor
  under ``/_next/``: a missing chunk must fail as a 404, not be parsed as HTML;
* ``/_next/static/`` names are content-hashed and cached for a year; everything else, ``index.html``
  first, is revalidated on every load so an upgrade is picked up at once.

The UI is installed as the router's ``default``, which Starlette calls only when no route matched
at all. So a route that matches the path but not the method still answers 405, trailing-slash
redirects still happen, and routers need no ordering relative to it. It runs inside
RequestGuardMiddleware, so the Host and Origin checks cover the UI as well.
"""

import mimetypes
import os
import stat
from pathlib import Path, PurePosixPath

import anyio
from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import Settings

# Where a wheel that bundles the UI would put it; BANYAN_WEB_DIR overrides it (docs/02 §8).
PACKAGE_DIR = Path(__file__).parent / "static"
RESERVED_PREFIXES = ("/api", "/mcp")
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
NOT_BUILT = "No web UI is installed: run `pnpm build` in web/ and set BANYAN_WEB_DIR=web/out (docs/13 §2)"
# A missing file with one of these suffixes is a 404, never the app shell. ``.txt`` covers the RSC
# payloads that <Link> asks for (``/contents/123.txt``); ``.html`` a stale link to an exported page.
ASSET_SUFFIXES = frozenset(
    ".js .mjs .css .map .json .txt .html .xml .webmanifest .png .jpg .jpeg .gif .svg .ico .webp .avif"
    " .bmp .woff .woff2 .ttf .otf .eot .wasm .mp4 .webm .mp3 .pdf".split()
)

# The Windows registry often maps .js to text/plain, and browsers refuse to run that as a module
# script; Python's own table is right, so pin the types the export cannot do without.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _is_asset(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in ASSET_SUFFIXES


def resolve_dir(settings: Settings) -> Path | None:
    """BANYAN_WEB_DIR when set, which must then hold an export; else a bundled copy; else none."""
    if settings.web_dir is not None:
        if not (settings.web_dir / "index.html").is_file():
            # Explicit configuration that cannot work fails at start-up, not as a 404 in the browser.
            raise RuntimeError(f"BANYAN_WEB_DIR={settings.web_dir} has no index.html; build it in web/ first")
        return settings.web_dir.resolve()
    if (PACKAGE_DIR / "index.html").is_file():
        return PACKAGE_DIR
    return None


class WebUI:
    """The router's not-found handler: serves the export, or explains that there is none."""

    def __init__(self, directory: Path | None, not_found: ASGIApp) -> None:
        self.files = StaticFiles(directory=directory) if directory is not None else None
        self.not_found = not_found

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope["path"]
        if scope["type"] != "http" or any(_under(path, prefix) for prefix in RESERVED_PREFIXES):
            await self.not_found(scope, receive, send)
            return
        if scope["method"] not in ("GET", "HEAD"):
            raise HTTPException(405, headers={"Allow": "GET, HEAD"})
        if self.files is None:
            raise HTTPException(404, NOT_BUILT)

        full_path, found = await _find(self.files, self.files.get_path(scope))
        if found is None and not _under(path, "/_next") and not _is_asset(path):
            full_path, found = await _find(self.files, "index.html")
        if found is None:
            raise HTTPException(404)
        response = self.files.file_response(full_path, found, scope)
        response.headers["cache-control"] = IMMUTABLE if path.startswith("/_next/static/") else REVALIDATE
        await response(scope, receive, send)


async def _find(files: StaticFiles, relative: str) -> tuple[str, os.stat_result | None]:
    """A regular file inside the export, or nothing. StaticFiles keeps the path inside it."""
    try:
        full_path, found = await anyio.to_thread.run_sync(files.lookup_path, relative)
    except (OSError, ValueError):  # a name too long, a NUL byte: not a file we have
        return "", None
    if found is None or not stat.S_ISREG(found.st_mode):
        return "", None
    return full_path, found


def install(app: FastAPI, settings: Settings) -> None:
    app.router.default = WebUI(resolve_dir(settings), app.router.default)
