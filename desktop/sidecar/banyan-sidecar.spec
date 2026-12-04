# PyInstaller build of the desktop sidecar (docs/13 §4.4): onedir, the banyan package with its
# migrations and the exported web UI, no ffprobe and no Node. scripts/build-desktop.sh runs it on
# each platform's own machine; PyInstaller cannot cross-compile.
# -*- mode: python -*-
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent.parent
WEB = Path(os.environ.get("BANYAN_WEB_OUT", ROOT / "web" / "out"))
if not (WEB / "index.html").is_file():
    raise SystemExit(f"No web export at {WEB}: run `pnpm build` in web/ first")

hiddenimports = [
    # Imported by name at run time rather than by an import statement.
    *collect_submodules("banyan"),
    *collect_submodules("uvicorn", filter=lambda name: "reload" not in name),
    "sqlalchemy.dialects.sqlite",
    "alembic.ddl.sqlite",
    # zoneinfo's fallback when the OS has no time zone database (Windows has none).
    *(["tzdata"] if sys.platform == "win32" else []),
]
datas = [
    # Alembic reads env.py and the revisions from files, so they ship as source next to the archive.
    *collect_data_files("banyan", subdir="migrations", include_py_files=True),
    *collect_data_files("banyan"),
    # The UI, where banyan/webui.py looks for a bundled copy (banyan/static).
    (str(WEB), "banyan/static"),
]
excludes = [
    # Desktop mode always uses SQLite in the data folder.
    "psycopg",
    "psycopg_binary",
    "psycopg_c",
    "psycopg_pool",
    # uvicorn --reload, YAML logging configs, and other development-only pieces.
    "watchfiles",
    "yaml",
    "tkinter",
    "_tkinter",
    "pytest",
    "mypy",
]

# Debug symbols are most of libpython's and uvloop's size. Not on Windows (no `strip` there) or macOS
# (stripping breaks the signatures PyInstaller has just made).
STRIP = sys.platform == "linux"

a = Analysis(
    [str(Path(SPECPATH) / "banyan_sidecar.py")],
    pathex=[str(ROOT / "backend")],
    hiddenimports=hiddenimports,
    datas=datas,
    excludes=excludes,
    noarchive=False,
    # Not 2: FastAPI turns docstrings into the API's descriptions.
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="banyan-sidecar",
    console=True,  # the shell talks to it over stdin and reads its stdout and stderr
    upx=False,  # packed binaries upset antivirus scanners
    strip=STRIP,
)
coll = COLLECT(exe, a.binaries, a.datas, name="banyan-sidecar", upx=False, strip=STRIP)
