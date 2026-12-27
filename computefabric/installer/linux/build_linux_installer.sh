#!/usr/bin/env bash
# Build self-contained Linux x86_64 Desktop Setup installers for ComputeFabric:
#   1. Single-file Linux Setup (.run) — zero Python/Node/root required
#   2. Debian / Ubuntu Desktop package (.deb) — installs to /opt/computefabric + app menu
#   3. SHA256SUMS-linux.txt
#
# Bundles:
#   - Pinned standalone Python 3.11 (python-build-standalone) + core pip packages
#   - Pinned portable Node.js 22 LTS (with built-in node:sqlite)
#   - Pre-compiled comm_server (dist/ + production node_modules only)
#   - ComputeFabricNotebook, ComputeAgent, computefabric_app, examples
#   - Relocatable CLI wrappers (bin/computefabric, bin/cf-cloud-worker, bin/pip)
#
# Usage:
#   ./computefabric/installer/linux/build_linux_installer.sh [--version 0.2.0] [--include-ml] [--skip-smoke-test]

set -euo pipefail

VERSION=""
INCLUDE_ML=0
SKIP_SMOKE_TEST=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="${2:-}"
      shift 2
      ;;
    --include-ml)
      INCLUDE_ML=1
      shift
      ;;
    --skip-smoke-test)
      SKIP_SMOKE_TEST=1
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
BUILD_ROOT="$APP_ROOT/build/desktop-linux-x86_64"
CACHE_DIR="$APP_ROOT/build/installer-cache"
STAGE_DIR="$BUILD_ROOT/stage"
DIST_DIR="$APP_ROOT/dist/linux"

# Pinned official upstream runtimes (SHA-256 verified)
PY_ARCHIVE_NAME="cpython-3.11.18+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PY_SHA256="5f30d27b1b62ad31d6a229d8da25a8d331fecde5ee64f8aef0ed53be0dadd0a3"

NODE_VERSION="v22.24.0"
NODE_ARCHIVE_NAME="node-${NODE_VERSION}-linux-x64.tar.xz"
NODE_URL="https://nodejs.org/dist/${NODE_VERSION}/${NODE_ARCHIVE_NAME}"
NODE_SHA256="d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2"

if [[ -z "$VERSION" ]]; then
  VERSION="$(grep -E '^version\s*=' "$APP_ROOT/pyproject.toml" | head -n1 | sed -E 's/.*"([^"]+)".*/\1/')"
fi
VERSION="${VERSION:-0.2.0}"

step() {
  echo ""
  echo "==> $1"
}

ensure_download() {
  local url="$1"
  local dest="$2"
  local expected_sha="$3"
  local fname
  fname="$(basename "$dest")"

  if [[ -f "$dest" ]]; then
    local existing_sha
    existing_sha="$(sha256sum "$dest" | awk '{print $1}')"
    if [[ "$existing_sha" == "$expected_sha" ]]; then
      echo "    Using cached $fname"
      return 0
    fi
    echo "    Cached $fname hash mismatch; re-downloading..."
    rm -f "$dest"
  fi

  echo "    Downloading $url"
  curl -fSL --retry 3 -o "${dest}.tmp" "$url"
  local actual_sha
  actual_sha="$(sha256sum "${dest}.tmp" | awk '{print $1}')"
  if [[ "$actual_sha" != "$expected_sha" ]]; then
    rm -f "${dest}.tmp"
    echo "SHA-256 verification failed for $url" >&2
    echo "Expected: $expected_sha" >&2
    echo "Actual:   $actual_sha" >&2
    exit 1
  fi
  mv "${dest}.tmp" "$dest"
}

mkdir -p "$CACHE_DIR" "$DIST_DIR"

step "Building ComputeFabric v${VERSION} self-contained Linux x86_64 Desktop Setup"

# 1. Download & verify pinned runtimes
step "Downloading verified standalone runtimes (Python 3.11 + Node.js ${NODE_VERSION})"
PY_ARCHIVE="$CACHE_DIR/$PY_ARCHIVE_NAME"
NODE_ARCHIVE="$CACHE_DIR/$NODE_ARCHIVE_NAME"
ensure_download "$PY_URL" "$PY_ARCHIVE" "$PY_SHA256"
ensure_download "$NODE_URL" "$NODE_ARCHIVE" "$NODE_SHA256"

# 2. Reset staging directory
step "Preparing staging directory ($STAGE_DIR)"
rm -rf "$BUILD_ROOT"
mkdir -p "$STAGE_DIR/runtime/node/bin" "$STAGE_DIR/app" "$STAGE_DIR/bin" "$STAGE_DIR/share/icons"

# 3. Extract standalone Python 3.11
step "Extracting standalone Python 3.11"
tar -xzf "$PY_ARCHIVE" -C "$STAGE_DIR/runtime"
BUNDLED_PY="$STAGE_DIR/runtime/python/bin/python3"
if [[ ! -x "$BUNDLED_PY" ]]; then
  echo "Bundled python3 not found at $BUNDLED_PY" >&2
  exit 1
fi

# 4. Extract portable Node.js 22 LTS (only bin/node + LICENSE needed)
step "Extracting portable Node.js ${NODE_VERSION}"
NODE_TMP="$BUILD_ROOT/node-tmp"
mkdir -p "$NODE_TMP"
tar -xJf "$NODE_ARCHIVE" -C "$NODE_TMP"
cp -f "$NODE_TMP/node-${NODE_VERSION}-linux-x64/bin/node" "$STAGE_DIR/runtime/node/bin/node"
chmod +x "$STAGE_DIR/runtime/node/bin/node"
if [[ -f "$NODE_TMP/node-${NODE_VERSION}-linux-x64/LICENSE" ]]; then
  cp -f "$NODE_TMP/node-${NODE_VERSION}-linux-x64/LICENSE" "$STAGE_DIR/runtime/node/LICENSE"
fi
rm -rf "$NODE_TMP"

# 5. Build CommServer TypeScript and stage production-only node_modules
step "Building comm_server and staging production dependencies"
SRC_COMM="$APP_ROOT/comm_server"
STAGE_COMM="$STAGE_DIR/app/comm_server"
mkdir -p "$STAGE_COMM"

(
  cd "$SRC_COMM"
  npm ci
  npm run build
)

cp -a "$SRC_COMM/dist" "$STAGE_COMM/dist"
find "$STAGE_COMM/dist" -name "*.map" -delete
cp -f "$SRC_COMM/package.json" "$SRC_COMM/package-lock.json" "$STAGE_COMM/"
(
  cd "$STAGE_COMM"
  npm ci --omit=dev --no-audit --no-fund
)

# 6. Stage Python application source
step "Staging ComputeFabric application files"
cp -a "$APP_ROOT/ComputeFabricNotebook" "$STAGE_DIR/app/ComputeFabricNotebook"
rm -rf "$STAGE_DIR/app/ComputeFabricNotebook/tests"
find "$STAGE_DIR/app/ComputeFabricNotebook" \( -name "__pycache__" -o -name "*.pyc" -o -name "Dockerfile" -o -name ".dockerignore" \) -exec rm -rf {} + 2>/dev/null || true

mkdir -p "$STAGE_DIR/app/ComputeAgent"
cp -a "$APP_ROOT/ComputeAgent/src" "$STAGE_DIR/app/ComputeAgent/src"
find "$STAGE_DIR/app/ComputeAgent" \( -name "__pycache__" -o -name "*.pyc" \) -exec rm -rf {} + 2>/dev/null || true

cp -a "$APP_ROOT/computefabric_app" "$STAGE_DIR/app/computefabric_app"
find "$STAGE_DIR/app/computefabric_app" \( -name "__pycache__" -o -name "*.pyc" \) -exec rm -rf {} + 2>/dev/null || true

if [[ -d "$APP_ROOT/examples" ]]; then
  cp -a "$APP_ROOT/examples" "$STAGE_DIR/app/examples"
  find "$STAGE_DIR/app/examples" \( -name "__pycache__" -o -name ".ipynb_checkpoints" \) -exec rm -rf {} + 2>/dev/null || true
fi

for f in LICENSE README.md pyproject.toml; do
  if [[ -f "$APP_ROOT/$f" ]]; then
    cp -f "$APP_ROOT/$f" "$STAGE_DIR/app/$f"
  fi
done
cp -f "$APP_ROOT/LICENSE" "$STAGE_DIR/LICENSE"
echo "$VERSION" > "$STAGE_DIR/VERSION"

# 7. Install ComputeFabric and its Python dependencies into bundled Python
step "Installing Python dependencies into bundled runtime"
if [[ "$INCLUDE_ML" -eq 1 ]]; then
  "$BUNDLED_PY" -m pip install --no-cache-dir --no-warn-script-location "$STAGE_DIR/app[ml]"
else
  "$BUNDLED_PY" -m pip install --no-cache-dir --no-warn-script-location "$STAGE_DIR/app"
fi

# Generate clean 256x256 PNG app icon (downscaled from repo logo if Pillow available, else copy directly)
ICON_SRC="$APP_ROOT/ComputeFabricNotebook/static/images/computefabric.png"
ICON_DST="$STAGE_DIR/share/icons/computefabric.png"
if [[ -f "$ICON_SRC" ]]; then
  "$BUNDLED_PY" -c "
import shutil, sys
src, dst = sys.argv[1], sys.argv[2]
try:
    from PIL import Image
    im = Image.open(src).convert('RGBA')
    im.thumbnail((256, 256))
    im.save(dst, format='PNG', optimize=True)
except Exception:
    shutil.copy2(src, dst)
" "$ICON_SRC" "$ICON_DST"
fi

# Rewrite hardcoded build-machine shebangs in runtime/python/bin/* so pip/ipython/etc. are 100% relocatable
rm -f "$STAGE_DIR/runtime/python/bin/computefabric" "$STAGE_DIR/runtime/python/bin/cf-cloud-worker"
for script in "$STAGE_DIR/runtime/python/bin/"*; do
  if [[ -f "$script" ]] && head -c 2 "$script" 2>/dev/null | grep -q '^#!'; then
    if head -n 1 "$script" | grep -q 'python'; then
      sed -i '1s|^#!.*|#!/usr/bin/env python3|' "$script"
    fi
  fi
done

# 8. Create relocatable CLI wrappers in bin/
step "Creating relocatable CLI wrappers"
cat > "$STAGE_DIR/bin/computefabric" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SELF_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
INSTALL_ROOT="$(cd "$(dirname "$SELF_PATH")/.." && pwd)"
export CF_APP_HOME="$INSTALL_ROOT/app"
export CF_NODE_BIN="$INSTALL_ROOT/runtime/node/bin/node"
export CF_PYTHON_BIN="$INSTALL_ROOT/runtime/python/bin/python3"
export PATH="$INSTALL_ROOT/bin:$INSTALL_ROOT/runtime/python/bin:$INSTALL_ROOT/runtime/node/bin:${PATH:-/usr/local/bin:/usr/bin:/bin}"
exec "$CF_PYTHON_BIN" -m computefabric_app "$@"
EOF
chmod +x "$STAGE_DIR/bin/computefabric"

cat > "$STAGE_DIR/bin/cf-cloud-worker" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SELF_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
INSTALL_ROOT="$(cd "$(dirname "$SELF_PATH")/.." && pwd)"
export CF_APP_HOME="$INSTALL_ROOT/app"
export CF_PYTHON_BIN="$INSTALL_ROOT/runtime/python/bin/python3"
export PATH="$INSTALL_ROOT/bin:$INSTALL_ROOT/runtime/python/bin:${PATH:-/usr/local/bin:/usr/bin:/bin}"
exec "$CF_PYTHON_BIN" -m computefabric_cloud.cli "$@"
EOF
chmod +x "$STAGE_DIR/bin/cf-cloud-worker"

for pshim in pip pip3 cf-pip; do
  cat > "$STAGE_DIR/bin/$pshim" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SELF_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
INSTALL_ROOT="$(cd "$(dirname "$SELF_PATH")/.." && pwd)"
exec "$INSTALL_ROOT/runtime/python/bin/python3" -m pip "$@"
EOF
  chmod +x "$STAGE_DIR/bin/$pshim"
done

# Clean Python caches to reduce package size
find "$STAGE_DIR/runtime/python" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

STAGE_MB="$(du -sm "$STAGE_DIR" | awk '{print $1}')"
echo "    Staged uncompressed size: ${STAGE_MB} MB"

# 9. Smoke-test staged bundle with isolated PATH (no system Python/Node)
if [[ "$SKIP_SMOKE_TEST" -eq 0 ]]; then
  step "Smoke-testing standalone bundle with isolated PATH (no system Python/Node)"
  SMOKE_DATA="$(mktemp -d)"
  SMOKE_WS="$(mktemp -d)"
  SMOKE_PORT=19881
  cleanup_smoke() {
    env -i HOME="$HOME" USER="${USER:-cf}" TMPDIR="${TMPDIR:-/tmp}" PATH="/usr/bin:/bin" CF_DATA_DIR="$SMOKE_DATA" CF_WORKSPACE_DIR="$SMOKE_WS" \
      "$STAGE_DIR/bin/computefabric" stop >/dev/null 2>&1 || true
    rm -rf "$SMOKE_DATA" "$SMOKE_WS"
  }
  trap cleanup_smoke EXIT

  env -i HOME="$HOME" USER="${USER:-cf}" TMPDIR="${TMPDIR:-/tmp}" PATH="/usr/bin:/bin" CF_DATA_DIR="$SMOKE_DATA" CF_WORKSPACE_DIR="$SMOKE_WS" \
    "$STAGE_DIR/bin/computefabric" start --no-browser --port "$SMOKE_PORT" --workspace "$SMOKE_WS"

  curl -fsS "http://127.0.0.1:${SMOKE_PORT}/health" | grep -q '"ok"'
  curl -fsS "http://127.0.0.1:${SMOKE_PORT}/" | grep -qi 'ComputeFabric'

  env -i HOME="$HOME" USER="${USER:-cf}" TMPDIR="${TMPDIR:-/tmp}" PATH="/usr/bin:/bin" CF_DATA_DIR="$SMOKE_DATA" CF_WORKSPACE_DIR="$SMOKE_WS" \
    "$STAGE_DIR/bin/computefabric" stop
  cleanup_smoke
  trap - EXIT
  echo "    Smoke test PASSED (zero system Python/Node on PATH)"
fi

# 10. Build single-file self-extracting Linux Setup (.run)
step "Building single-file Linux Desktop Setup (.run)"
PAYLOAD_TGZ="$BUILD_ROOT/payload.tar.gz"
tar -czf "$PAYLOAD_TGZ" -C "$STAGE_DIR" .

RUN_HEADER="$BUILD_ROOT/run_header.sh"
cat > "$RUN_HEADER" <<'HEADER_EOF'
#!/usr/bin/env bash
# ComputeFabric Self-Contained Desktop Setup (Linux x86_64)
# Bundles Python 3.11 + Node.js 22 LTS + ComputeFabric Notebook & CommServer. Zero prerequisites required.
set -euo pipefail

BUNDLE_VERSION="__CF_VERSION__"
INSTALL_DIR=""
INSTALL_ONLY=0
SYSTEM_INSTALL=0
NO_BROWSER=0
LAN_MODE=0
UNINSTALL=0
PORT_ARG=""

show_help() {
  cat <<'HELP'
ComputeFabric Self-Contained Desktop Setup (Linux x86_64)

Quick Start (Install & Launch in 1 step, no sudo required):
  chmod +x ComputeFabric-Setup-linux-x86_64.run
  ./ComputeFabric-Setup-linux-x86_64.run

Options:
  --install-only       Install ComputeFabric & Desktop menu icon without launching
  --system             Install system-wide to /opt/computefabric (requires root/sudo)
  --install-dir <DIR>  Custom installation directory
  --no-browser         Start background server without opening a browser window
  --lan                Launch with LAN worker discovery enabled
  --port <PORT>        Preferred local port (default: 18780)
  --uninstall          Uninstall ComputeFabric from the target install directory
  --version            Print installer version and exit
  -h, --help           Show this help message
HELP
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) show_help; exit 0 ;;
    --version) echo "ComputeFabric Setup ${BUNDLE_VERSION} (Linux x86_64)"; exit 0 ;;
    --install-only) INSTALL_ONLY=1; shift ;;
    --system) SYSTEM_INSTALL=1; shift ;;
    --no-browser) NO_BROWSER=1; shift ;;
    --lan) LAN_MODE=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --install-dir)
      if [[ $# -lt 2 ]] || [[ -z "${2:-}" ]]; then echo "Error: --install-dir requires a path" >&2; exit 2; fi
      INSTALL_DIR="$2"; shift 2 ;;
    --install-dir=*) INSTALL_DIR="${1#*=}"; shift ;;
    --port)
      if [[ $# -lt 2 ]] || [[ -z "${2:-}" ]]; then echo "Error: --port requires a port number" >&2; exit 2; fi
      PORT_ARG="$2"; shift 2 ;;
    --port=*) PORT_ARG="${1#*=}"; shift ;;
    *) echo "Unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

if [[ "$SYSTEM_INSTALL" -eq 1 ]] || [[ "$(id -u)" -eq 0 && -z "$INSTALL_DIR" ]]; then
  DEFAULT_INSTALL_DIR="/opt/computefabric"
  BIN_LINK_DIR="/usr/local/bin"
  APPS_DIR="/usr/share/applications"
  ICON_DIR="/usr/share/icons/hicolor/256x256/apps"
else
  DEFAULT_INSTALL_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/computefabric-app"
  BIN_LINK_DIR="$HOME/.local/bin"
  APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
fi

INSTALL_DIR="${INSTALL_DIR:-$DEFAULT_INSTALL_DIR}"

if [[ "$UNINSTALL" -eq 1 ]]; then
  echo "==> Uninstalling ComputeFabric from $INSTALL_DIR..."
  if [[ -x "$INSTALL_DIR/bin/computefabric" ]]; then
    "$INSTALL_DIR/bin/computefabric" stop >/dev/null 2>&1 || true
  fi
  rm -f "$BIN_LINK_DIR/computefabric" "$BIN_LINK_DIR/cf-cloud-worker"
  rm -f "$APPS_DIR/computefabric.desktop" "$ICON_DIR/computefabric.png"
  rm -rf "$INSTALL_DIR"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
  echo "==> ComputeFabric uninstalled cleanly."
  exit 0
fi

# Stop any existing ComputeFabric server installed at target location before upgrading
if [[ -x "$INSTALL_DIR/bin/computefabric" ]]; then
  "$INSTALL_DIR/bin/computefabric" stop >/dev/null 2>&1 || true
fi

ARCHIVE_LINE="$(awk '/^__CF_ARCHIVE_BELOW__$/ {print NR + 1; exit 0;}' "$0")"
if [[ -z "$ARCHIVE_LINE" ]] || [[ ! -r "$0" ]]; then
  echo "Error: Could not locate embedded archive payload in $0." >&2
  exit 1
fi

echo "==> Installing ComputeFabric v${BUNDLE_VERSION} to $INSTALL_DIR..."
INSTALL_PARENT="$(dirname "$INSTALL_DIR")"
mkdir -p "$INSTALL_PARENT" "$BIN_LINK_DIR" "$APPS_DIR" "$ICON_DIR"

STAGE_TMP="$(mktemp -d "${INSTALL_PARENT}/.computefabric-stage.XXXXXX")"
if ! tail -n +"$ARCHIVE_LINE" "$0" | tar -xz -C "$STAGE_TMP"; then
  rm -rf "$STAGE_TMP"
  echo "Error: Archive extraction failed; existing installation was untouched." >&2
  exit 1
fi

if [[ -d "$INSTALL_DIR" ]]; then
  OLD_TMP="$(mktemp -d "${INSTALL_PARENT}/.computefabric-old.XXXXXX")"
  rmdir "$OLD_TMP"
  mv "$INSTALL_DIR" "$OLD_TMP"
  mv "$STAGE_TMP" "$INSTALL_DIR"
  rm -rf "$OLD_TMP"
else
  mv "$STAGE_TMP" "$INSTALL_DIR"
fi

# Symlink CLI commands
ln -sf "$INSTALL_DIR/bin/computefabric" "$BIN_LINK_DIR/computefabric"
ln -sf "$INSTALL_DIR/bin/cf-cloud-worker" "$BIN_LINK_DIR/cf-cloud-worker"

# Install icon and XDG Desktop entry
ICON_REF="utilities-terminal"
if [[ -f "$INSTALL_DIR/share/icons/computefabric.png" ]]; then
  cp -f "$INSTALL_DIR/share/icons/computefabric.png" "$ICON_DIR/computefabric.png"
  ICON_REF="$ICON_DIR/computefabric.png"
fi

cat > "$APPS_DIR/computefabric.desktop" <<DESKTOP_EOF
[Desktop Entry]
Type=Application
Name=ComputeFabric Notebook
GenericName=Distributed Python Notebook
Comment=Offline-capable distributed Python notebook across LAN and Cloud GPUs
Exec="$INSTALL_DIR/bin/computefabric" start
Icon=$ICON_REF
Terminal=false
Categories=Development;Science;Education;
Keywords=python;notebook;jupyter;distributed;gpu;cluster;
StartupNotify=true
Actions=lan;stop;

[Desktop Action lan]
Name=Launch in LAN Cluster Mode
Exec="$INSTALL_DIR/bin/computefabric" start --lan

[Desktop Action stop]
Name=Stop ComputeFabric Server
Exec="$INSTALL_DIR/bin/computefabric" stop
DESKTOP_EOF
chmod 644 "$APPS_DIR/computefabric.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true

echo "==> Installed ComputeFabric v${BUNDLE_VERSION}:"
echo "    App:     $INSTALL_DIR"
echo "    CLI:     $BIN_LINK_DIR/computefabric"
echo "    Desktop: $APPS_DIR/computefabric.desktop"

if [[ ":${PATH:-}:" != *":$BIN_LINK_DIR:"* ]]; then
  echo ""
  echo "Tip: Add $BIN_LINK_DIR to your PATH (e.g. export PATH=\"$BIN_LINK_DIR:\$PATH\") to run 'computefabric' from any terminal."
fi

if [[ "$INSTALL_ONLY" -eq 1 ]]; then
  echo ""
  echo "Installation complete! Launch anytime with:"
  echo "  $BIN_LINK_DIR/computefabric start"
  exit 0
fi

START_ARGS=(start)
if [[ "$NO_BROWSER" -eq 1 ]]; then START_ARGS+=(--no-browser); fi
if [[ "$LAN_MODE" -eq 1 ]]; then START_ARGS+=(--lan); fi
if [[ -n "$PORT_ARG" ]]; then START_ARGS+=(--port "$PORT_ARG"); fi

exec "$INSTALL_DIR/bin/computefabric" "${START_ARGS[@]}"
__CF_ARCHIVE_BELOW__
HEADER_EOF

sed -i "s/__CF_VERSION__/${VERSION}/g" "$RUN_HEADER"
RUN_STABLE="$DIST_DIR/ComputeFabric-Setup-linux-x86_64.run"
RUN_VERSIONED="$DIST_DIR/ComputeFabric-Setup-${VERSION}-linux-x86_64.run"
cat "$RUN_HEADER" "$PAYLOAD_TGZ" > "$RUN_STABLE"
chmod +x "$RUN_STABLE"
cp -f "$RUN_STABLE" "$RUN_VERSIONED"
chmod +x "$RUN_VERSIONED"
RUN_SIZE_MB="$(du -m "$RUN_STABLE" | awk '{print $1}')"
echo "    Built: $RUN_STABLE (${RUN_SIZE_MB} MB)"

# 11. Build Debian / Ubuntu Desktop .deb package
step "Building Debian / Ubuntu Desktop .deb package"
DEB_ROOT="$BUILD_ROOT/deb-pkg"
rm -rf "$DEB_ROOT"
mkdir -p \
  "$DEB_ROOT/DEBIAN" \
  "$DEB_ROOT/opt/computefabric" \
  "$DEB_ROOT/usr/local/bin" \
  "$DEB_ROOT/usr/share/applications" \
  "$DEB_ROOT/usr/share/icons/hicolor/256x256/apps"

cp -a "$STAGE_DIR/." "$DEB_ROOT/opt/computefabric/"
ln -sf "/opt/computefabric/bin/computefabric" "$DEB_ROOT/usr/local/bin/computefabric"

if [[ -f "$STAGE_DIR/share/icons/computefabric.png" ]]; then
  cp -f "$STAGE_DIR/share/icons/computefabric.png" "$DEB_ROOT/usr/share/icons/hicolor/256x256/apps/computefabric.png"
fi

cat > "$DEB_ROOT/usr/share/applications/computefabric.desktop" <<'DESKTOP_EOF'
[Desktop Entry]
Type=Application
Name=ComputeFabric Notebook
GenericName=Distributed Python Notebook
Comment=Offline-capable distributed Python notebook across LAN and Cloud GPUs
Exec=/opt/computefabric/bin/computefabric start
Icon=computefabric
Terminal=false
Categories=Development;Science;Education;
Keywords=python;notebook;jupyter;distributed;gpu;cluster;
StartupNotify=true
Actions=lan;stop;

[Desktop Action lan]
Name=Launch in LAN Cluster Mode
Exec=/opt/computefabric/bin/computefabric start --lan

[Desktop Action stop]
Name=Stop ComputeFabric Server
Exec=/opt/computefabric/bin/computefabric stop
DESKTOP_EOF

INSTALLED_KB="$(du -sk "$DEB_ROOT/opt/computefabric" | awk '{print $1}')"
cat > "$DEB_ROOT/DEBIAN/control" <<CONTROL_EOF
Package: computefabric
Version: ${VERSION}
Section: devel
Priority: optional
Architecture: amd64
Installed-Size: ${INSTALLED_KB}
Maintainer: ComputeFabric <maintainers@computefabric.dev>
Homepage: https://computefabric.pages.dev/
Description: ComputeFabric Distributed Python Notebook (Self-Contained Desktop App)
 Run an offline-capable Python notebook on your laptop and distribute cells or
 cf.map() functions across LAN machines and Cloud GPU VMs.
 Bundles standalone Python 3.11 and Node.js 22 LTS with zero prerequisites.
CONTROL_EOF

cat > "$DEB_ROOT/DEBIAN/postinst" <<'POSTINST_EOF'
#!/usr/bin/env bash
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q /usr/share/icons/hicolor >/dev/null 2>&1 || true
echo ""
echo "ComputeFabric installed! Launch from your application menu or run:"
echo "  computefabric start"
echo ""
POSTINST_EOF
chmod 755 "$DEB_ROOT/DEBIAN/postinst"

cat > "$DEB_ROOT/DEBIAN/prerm" <<'PRERM_EOF'
#!/usr/bin/env bash
set -e
if [[ -x /opt/computefabric/bin/computefabric ]]; then
  /opt/computefabric/bin/computefabric stop >/dev/null 2>&1 || true
fi
PRERM_EOF
chmod 755 "$DEB_ROOT/DEBIAN/prerm"

DEB_STABLE="$DIST_DIR/ComputeFabric-Setup-linux-amd64.deb"
DEB_VERSIONED="$DIST_DIR/computefabric_${VERSION}_amd64.deb"
dpkg-deb --root-owner-group --build "$DEB_ROOT" "$DEB_VERSIONED"
cp -f "$DEB_VERSIONED" "$DEB_STABLE"
DEB_SIZE_MB="$(du -m "$DEB_STABLE" | awk '{print $1}')"
echo "    Built: $DEB_STABLE (${DEB_SIZE_MB} MB)"

# 12. Write SHA256SUMS-linux.txt
step "Generating SHA256SUMS-linux.txt"
(
  cd "$DIST_DIR"
  sha256sum \
    "ComputeFabric-Setup-linux-x86_64.run" \
    "ComputeFabric-Setup-${VERSION}-linux-x86_64.run" \
    "ComputeFabric-Setup-linux-amd64.deb" \
    "computefabric_${VERSION}_amd64.deb" \
    > SHA256SUMS-linux.txt
)
cat "$DIST_DIR/SHA256SUMS-linux.txt"

echo ""
echo "===================================================================="
echo " SUCCESS! Linux Desktop Setup packages ready in: $DIST_DIR"
echo "===================================================================="
