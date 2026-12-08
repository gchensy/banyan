#!/usr/bin/env bash
# Builds the desktop installers for this machine's OS and architecture (docs/13 §4.4):
#
#   1. the web export (web/out), unless BANYAN_WEB_OUT points at one that exists;
#   2. the sidecar: PyInstaller onedir of backend/ plus the export, in a virtualenv of its own
#      (no dev dependencies, no ffprobe, no Node) → desktop/resources/sidecar/;
#   3. the main-process bundle and electron-builder → desktop/release/.
#
#   scripts/build-desktop.sh                 # all three
#   scripts/build-desktop.sh --sidecar-only  # 1 and 2; then `cd desktop && pnpm start` runs it
#
# PyInstaller cannot cross-compile: each OS and architecture builds on its own machine (CI does).
# Signing is optional: with CSC_LINK on macOS, or WIN_CSC_LINK / CSC_LINK on Windows,
# electron-builder signs and the build is marked as signed, which is what lets it install updates by
# itself (docs/13 §4.3). Linux builds are never marked signed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# Git Bash on Windows: hand native programs (uv, Python) C:/… paths rather than /c/….
if command -v cygpath >/dev/null 2>&1; then ROOT="$(cygpath -m "$ROOT")"; fi
WORK="${BANYAN_BUILD_DIR:-$ROOT/desktop/.build}"
PYTHON="${BANYAN_SIDECAR_PYTHON:-3.12}"  # the Docker image's Python
PYINSTALLER="pyinstaller==6.22.3"

step() { printf '\n==> %s\n' "$*"; }

export BANYAN_WEB_OUT="${BANYAN_WEB_OUT:-$ROOT/web/out}"
if [ ! -f "$BANYAN_WEB_OUT/index.html" ]; then
  step "web export"
  (cd "$ROOT/web" && pnpm install --frozen-lockfile && pnpm build)
fi

step "sidecar: $PYINSTALLER on Python $PYTHON"
if [ "$(uname -s)-$(uname -m)" = "Darwin-x86_64" ]; then
  # cryptography publishes no Intel-macOS wheels since 51, so uv compiles it here. Link OpenSSL
  # statically: a dynamic build leaves the frozen app with a libssl that does not match it. No uv
  # cache, or a wheel built the other way would be reused.
  export OPENSSL_STATIC=1 OPENSSL_DIR="$(brew --prefix openssl@3)" UV_NO_CACHE=1
fi
rm -rf "$WORK/pyinstaller"
(
  cd "$ROOT/backend"
  UV_PROJECT_ENVIRONMENT="$WORK/venv" uv run --locked --no-dev --python "$PYTHON" \
    --with "$PYINSTALLER" \
    pyinstaller --noconfirm --clean --log-level WARN \
    --distpath "$WORK/pyinstaller/dist" --workpath "$WORK/pyinstaller/work" \
    "$ROOT/desktop/sidecar/banyan-sidecar.spec"
)
rm -rf "$ROOT/desktop/resources/sidecar"
mkdir -p "$ROOT/desktop/resources"
cp -R "$WORK/pyinstaller/dist/banyan-sidecar" "$ROOT/desktop/resources/sidecar"
echo "sidecar: $(du -sh "$ROOT/desktop/resources/sidecar" | cut -f1)"
[ "${1:-}" = "--sidecar-only" ] && exit 0

step "shell"
cd "$ROOT/desktop"
pnpm install --frozen-lockfile
pnpm run build
# Unset empty signing vars: CI exports unset secrets as "", and electron-builder on macOS treats a
# defined-but-empty CSC_LINK as a file path (resolving "" to cwd and failing with "not a file").
if [ -z "${CSC_LINK:-}" ]; then unset CSC_LINK CSC_KEY_PASSWORD; fi
if [ -z "${WIN_CSC_LINK:-}" ]; then unset WIN_CSC_LINK WIN_CSC_KEY_PASSWORD; fi
args=(--publish never)
case "$(uname -s)" in
  Darwin)
    args+=(--mac "--$(uname -m | sed 's/x86_64/x64/')")
    if [ -n "${CSC_LINK:-}" ]; then
      args+=(-c.extraMetadata.banyanSigned=true)
    else
      # Ad-hoc: Apple Silicon runs nothing unsigned, and the hardened runtime needs a real identity.
      args+=(-c.mac.identity=- -c.mac.hardenedRuntime=false)
    fi
    ;;
  Linux)
    args+=(--linux --x64)
    ;;
  MINGW* | MSYS* | CYGWIN*)
    args+=(--win --x64)
    if [ -n "${WIN_CSC_LINK:-}${CSC_LINK:-}" ]; then
      args+=(-c.extraMetadata.banyanSigned=true)
    fi
    ;;
  *) echo "unsupported OS: $(uname -s)" >&2; exit 1 ;;
esac
pnpm exec electron-builder "${args[@]}"

step "sizes"
for file in release/*.dmg release/*.zip release/*.exe release/*.AppImage release/*.deb; do
  [ -f "$file" ] && printf '%s\t%s\n' "$(du -h "$file" | cut -f1)" "$file"
done
true
