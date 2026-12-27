#!/usr/bin/env bash
# Build a self-contained macOS .app bundle and drag-and-drop .dmg installer for ComputeFabric.
#
# Supports both Apple Silicon (arm64) and Intel (x64):
#   ./computefabric/installer/macos/build_macos_installer.sh --arch arm64 [--version 0.2.0] [--include-ml] [--skip-smoke-test]
#   ./computefabric/installer/macos/build_macos_installer.sh --arch x64   [--version 0.2.0] [--include-ml] [--skip-smoke-test]
#
# Bundles:
#   - ComputeFabric.app (Info.plist + native .icns icon + Finder launcher + CLI wrappers)
#   - Pinned standalone Python 3.11 (python-build-standalone) + core pip packages
#   - Pinned portable Node.js 22 LTS (with built-in node:sqlite)
#   - Pre-compiled comm_server (dist/ + production node_modules only)
#   - ComputeFabricNotebook, ComputeAgent, computefabric_app, examples
#   - Ad-hoc codesigned for Apple Silicon / macOS execution
#   - Compressed UDZO .dmg with Applications symlink + SHA256SUMS-macos-<arch>.txt

set -euo pipefail

VERSION=""
ARCH=""
INCLUDE_ML=0
SKIP_SMOKE_TEST=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="${2:-}"
      shift 2
      ;;
    --arch)
      ARCH="${2:-}"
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

if [[ -z "$ARCH" ]]; then
  HOST_ARCH="$(uname -m)"
  if [[ "$HOST_ARCH" == "arm64" ]] || [[ "$HOST_ARCH" == "aarch64" ]]; then
    ARCH="arm64"
  else
    ARCH="x64"
  fi
fi

# Pinned official upstream macOS runtimes (SHA-256 verified)
NODE_VERSION="v22.24.0"
case "$ARCH" in
  arm64)
    PY_ARCHIVE_NAME="cpython-3.11.18+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
    PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
    PY_SHA256="4532afc17efb9c01267f8ff8e691b5cbd7479e5dfa77c8987043c8d6124af2c8"
    NODE_ARCHIVE_NAME="node-${NODE_VERSION}-darwin-arm64.tar.gz"
    NODE_URL="https://nodejs.org/dist/${NODE_VERSION}/${NODE_ARCHIVE_NAME}"
    NODE_SHA256="3c50870c74752340f1413be9b5005f1b1d71dbbe8e1a890a9425568614a75b5b"
    NODE_EXTRACTED_DIR="node-${NODE_VERSION}-darwin-arm64"
    ;;
  x64)
    PY_ARCHIVE_NAME="cpython-3.11.18+20261215-x86_64-apple-darwin-install_only_stripped.tar.gz"
    PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%2B20261215-x86_64-apple-darwin-install_only_stripped.tar.gz"
    PY_SHA256="56b1ed9e7e9a6b70e827026058a0fdba5bbaab843df22d0da376a05a99feea15"
    NODE_ARCHIVE_NAME="node-${NODE_VERSION}-darwin-x64.tar.gz"
    NODE_URL="https://nodejs.org/dist/${NODE_VERSION}/${NODE_ARCHIVE_NAME}"
    NODE_SHA256="c31d8e8e0312aa534472f9bbc08745cc00df11ec32038a29a52c34a486478741"
    NODE_EXTRACTED_DIR="node-${NODE_VERSION}-darwin-x64"
    ;;
  *)
    echo "Unsupported macOS arch: $ARCH (expected arm64 or x64)" >&2
    exit 2
    ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
BUILD_ROOT="$APP_ROOT/build/desktop-macos-${ARCH}"
CACHE_DIR="$APP_ROOT/build/installer-cache"
APP_BUNDLE="$BUILD_ROOT/ComputeFabric.app"
RES_DIR="$APP_BUNDLE/Contents/Resources"
DIST_DIR="$APP_ROOT/dist/macos"

if [[ -z "$VERSION" ]]; then
  VERSION="$(grep -E '^version[[:space:]]*=' "$APP_ROOT/pyproject.toml" | head -n1 | sed -E 's/.*"([^"]+)".*/\1/')"
fi
VERSION="${VERSION:-0.2.0}"

step() {
  echo ""
  echo "==> $1"
}

sha256_file() {
  shasum -a 256 "$1" | awk '{print $1}'
}

ensure_download() {
  local url="$1"
  local dest="$2"
  local expected_sha="$3"
  local fname
  fname="$(basename "$dest")"

  if [[ -f "$dest" ]]; then
    local existing_sha
    existing_sha="$(sha256_file "$dest")"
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
  actual_sha="$(sha256_file "${dest}.tmp")"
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

step "Building ComputeFabric v${VERSION} self-contained macOS (${ARCH}) .app & .dmg"

# 1. Download & verify pinned runtimes
step "Downloading verified standalone runtimes (Python 3.11 + Node.js ${NODE_VERSION})"
PY_ARCHIVE="$CACHE_DIR/$PY_ARCHIVE_NAME"
NODE_ARCHIVE="$CACHE_DIR/$NODE_ARCHIVE_NAME"
ensure_download "$PY_URL" "$PY_ARCHIVE" "$PY_SHA256"
ensure_download "$NODE_URL" "$NODE_ARCHIVE" "$NODE_SHA256"

# 2. Create ComputeFabric.app bundle skeleton
step "Preparing ComputeFabric.app bundle ($APP_BUNDLE)"
rm -rf "$BUILD_ROOT"
mkdir -p \
  "$APP_BUNDLE/Contents/MacOS" \
  "$RES_DIR/runtime/node/bin" \
  "$RES_DIR/app" \
  "$RES_DIR/bin"

# 3. Extract standalone Python 3.11
step "Extracting standalone Python 3.11 (${ARCH})"
tar -xzf "$PY_ARCHIVE" -C "$RES_DIR/runtime"
BUNDLED_PY="$RES_DIR/runtime/python/bin/python3"
if [[ ! -x "$BUNDLED_PY" ]]; then
  echo "Bundled python3 not found at $BUNDLED_PY" >&2
  exit 1
fi

# 4. Extract portable Node.js 22 LTS (only bin/node + LICENSE needed)
step "Extracting portable Node.js ${NODE_VERSION} (${ARCH})"
NODE_TMP="$BUILD_ROOT/node-tmp"
mkdir -p "$NODE_TMP"
tar -xzf "$NODE_ARCHIVE" -C "$NODE_TMP"
cp -f "$NODE_TMP/${NODE_EXTRACTED_DIR}/bin/node" "$RES_DIR/runtime/node/bin/node"
chmod +x "$RES_DIR/runtime/node/bin/node"
if [[ -f "$NODE_TMP/${NODE_EXTRACTED_DIR}/LICENSE" ]]; then
  cp -f "$NODE_TMP/${NODE_EXTRACTED_DIR}/LICENSE" "$RES_DIR/runtime/node/LICENSE"
fi
rm -rf "$NODE_TMP"

# 5. Build CommServer TypeScript and stage production-only node_modules
step "Building comm_server and staging production dependencies"
SRC_COMM="$APP_ROOT/comm_server"
STAGE_COMM="$RES_DIR/app/comm_server"
mkdir -p "$STAGE_COMM"

(
  cd "$SRC_COMM"
  npm ci
  npm run build
)

cp -R "$SRC_COMM/dist" "$STAGE_COMM/dist"
find "$STAGE_COMM/dist" -name "*.map" -delete
cp -f "$SRC_COMM/package.json" "$SRC_COMM/package-lock.json" "$STAGE_COMM/"
(
  cd "$STAGE_COMM"
  npm ci --omit=dev --no-audit --no-fund
)

# 6. Stage Python application source
step "Staging ComputeFabric application files"
cp -R "$APP_ROOT/ComputeFabricNotebook" "$RES_DIR/app/ComputeFabricNotebook"
rm -rf "$RES_DIR/app/ComputeFabricNotebook/tests"
find "$RES_DIR/app/ComputeFabricNotebook" \( -name "__pycache__" -o -name "*.pyc" -o -name "Dockerfile" -o -name ".dockerignore" \) -exec rm -rf {} + 2>/dev/null || true

mkdir -p "$RES_DIR/app/ComputeAgent"
cp -R "$APP_ROOT/ComputeAgent/src" "$RES_DIR/app/ComputeAgent/src"
find "$RES_DIR/app/ComputeAgent" \( -name "__pycache__" -o -name "*.pyc" \) -exec rm -rf {} + 2>/dev/null || true

cp -R "$APP_ROOT/computefabric_app" "$RES_DIR/app/computefabric_app"
find "$RES_DIR/app/computefabric_app" \( -name "__pycache__" -o -name "*.pyc" \) -exec rm -rf {} + 2>/dev/null || true

if [[ -d "$APP_ROOT/examples" ]]; then
  cp -R "$APP_ROOT/examples" "$RES_DIR/app/examples"
  find "$RES_DIR/app/examples" \( -name "__pycache__" -o -name ".ipynb_checkpoints" \) -exec rm -rf {} + 2>/dev/null || true
fi

for f in LICENSE README.md pyproject.toml; do
  if [[ -f "$APP_ROOT/$f" ]]; then
    cp -f "$APP_ROOT/$f" "$RES_DIR/app/$f"
  fi
done
echo "$VERSION" > "$RES_DIR/VERSION"

# 7. Install ComputeFabric and its Python dependencies into bundled Python
step "Installing Python dependencies into bundled runtime"
if [[ "$INCLUDE_ML" -eq 1 ]]; then
  "$BUNDLED_PY" -m pip install --no-cache-dir --no-warn-script-location "$RES_DIR/app[ml]"
else
  "$BUNDLED_PY" -m pip install --no-cache-dir --no-warn-script-location "$RES_DIR/app"
fi

# Rewrite hardcoded build-machine shebangs in runtime/python/bin/* so pip/ipython/etc. are 100% relocatable
rm -f "$RES_DIR/runtime/python/bin/computefabric" "$RES_DIR/runtime/python/bin/cf-cloud-worker"
for script in "$RES_DIR/runtime/python/bin/"*; do
  if [[ -f "$script" ]] && head -c 2 "$script" 2>/dev/null | grep -q '^#!'; then
    if head -n 1 "$script" | grep -q 'python'; then
      sed -i '' '1s|^#!.*|#!/usr/bin/env python3|' "$script"
    fi
  fi
done

# 8. Build native macOS .icns icon from ComputeFabric logo PNG
step "Generating ComputeFabric.icns app icon"
ICON_SRC="$APP_ROOT/ComputeFabricNotebook/static/images/computefabric.png"
if [[ -f "$ICON_SRC" ]] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  ICONSET_DIR="$BUILD_ROOT/ComputeFabric.iconset"
  mkdir -p "$ICONSET_DIR"
  sips -z 16 16     "$ICON_SRC" --out "$ICONSET_DIR/icon_16x16.png"      >/dev/null
  sips -z 32 32     "$ICON_SRC" --out "$ICONSET_DIR/icon_16x16@2x.png"   >/dev/null
  sips -z 32 32     "$ICON_SRC" --out "$ICONSET_DIR/icon_32x32.png"      >/dev/null
  sips -z 64 64     "$ICON_SRC" --out "$ICONSET_DIR/icon_32x32@2x.png"   >/dev/null
  sips -z 128 128   "$ICON_SRC" --out "$ICONSET_DIR/icon_128x128.png"    >/dev/null
  sips -z 256 256   "$ICON_SRC" --out "$ICONSET_DIR/icon_128x128@2x.png" >/dev/null
  sips -z 256 256   "$ICON_SRC" --out "$ICONSET_DIR/icon_256x256.png"    >/dev/null
  sips -z 512 512   "$ICON_SRC" --out "$ICONSET_DIR/icon_256x256@2x.png" >/dev/null
  sips -z 512 512   "$ICON_SRC" --out "$ICONSET_DIR/icon_512x512.png"    >/dev/null
  sips -z 1024 1024 "$ICON_SRC" --out "$ICONSET_DIR/icon_512x512@2x.png" >/dev/null
  iconutil -c icns "$ICONSET_DIR" -o "$RES_DIR/ComputeFabric.icns"
  rm -rf "$ICONSET_DIR"
fi

# 9. Write Info.plist, Finder app launcher, and relocatable CLI wrappers
step "Writing Info.plist, app launcher, and CLI wrappers"
cat > "$APP_BUNDLE/Contents/Info.plist" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>ComputeFabric</string>
    <key>CFBundleExecutable</key>
    <string>ComputeFabric</string>
    <key>CFBundleIconFile</key>
    <string>ComputeFabric</string>
    <key>CFBundleIdentifier</key>
    <string>dev.computefabric.notebook</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>ComputeFabric</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${VERSION}</string>
    <key>LSMinimumSystemVersion</key>
    <string>12.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSHumanReadableCopyright</key>
    <string>Apache License 2.0 — ComputeFabric</string>
</dict>
</plist>
PLIST_EOF

# Portable symlink resolver helper embedded in macOS scripts (works on all macOS versions)
cat > "$RES_DIR/bin/computefabric" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SOURCE="${BASH_SOURCE[0]}"
while [[ -L "$SOURCE" ]]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
RES_DIR="$(cd -P "$(dirname "$SOURCE")/.." && pwd)"
export CF_APP_HOME="$RES_DIR/app"
export CF_NODE_BIN="$RES_DIR/runtime/node/bin/node"
export CF_PYTHON_BIN="$RES_DIR/runtime/python/bin/python3"
export PATH="$RES_DIR/bin:$RES_DIR/runtime/python/bin:$RES_DIR/runtime/node/bin:${PATH:-/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin}"
exec "$CF_PYTHON_BIN" -m computefabric_app "$@"
EOF
chmod +x "$RES_DIR/bin/computefabric"

cat > "$RES_DIR/bin/cf-cloud-worker" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SOURCE="${BASH_SOURCE[0]}"
while [[ -L "$SOURCE" ]]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
RES_DIR="$(cd -P "$(dirname "$SOURCE")/.." && pwd)"
export CF_APP_HOME="$RES_DIR/app"
export CF_PYTHON_BIN="$RES_DIR/runtime/python/bin/python3"
export PATH="$RES_DIR/bin:$RES_DIR/runtime/python/bin:${PATH:-/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin}"
exec "$CF_PYTHON_BIN" -m computefabric_cloud.cli "$@"
EOF
chmod +x "$RES_DIR/bin/cf-cloud-worker"

for pshim in pip pip3 cf-pip; do
  cat > "$RES_DIR/bin/$pshim" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SOURCE="${BASH_SOURCE[0]}"
while [[ -L "$SOURCE" ]]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
RES_DIR="$(cd -P "$(dirname "$SOURCE")/.." && pwd)"
exec "$RES_DIR/runtime/python/bin/python3" -m pip "$@"
EOF
  chmod +x "$RES_DIR/bin/$pshim"
done

# Main macOS GUI launcher invoked when user double-clicks ComputeFabric.app in Finder
cat > "$APP_BUNDLE/Contents/MacOS/ComputeFabric" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SOURCE="${BASH_SOURCE[0]}"
while [[ -L "$SOURCE" ]]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
CONTENTS_DIR="$(cd -P "$(dirname "$SOURCE")/.." && pwd)"
RES_DIR="$CONTENTS_DIR/Resources"
LOG_DIR="$HOME/Library/Application Support/ComputeFabric/logs"
mkdir -p "$LOG_DIR"
LAUNCH_LOG="$LOG_DIR/macos_launch.log"

if [[ $# -gt 0 ]]; then
  exec "$RES_DIR/bin/computefabric" "$@"
fi

if ! "$RES_DIR/bin/computefabric" start >> "$LAUNCH_LOG" 2>&1; then
  /usr/bin/osascript -e 'display alert "ComputeFabric failed to start" message "Check ~/Library/Application Support/ComputeFabric/logs/macos_launch.log for details." as critical' >/dev/null 2>&1 || true
  exit 1
fi
EOF
chmod +x "$APP_BUNDLE/Contents/MacOS/ComputeFabric"

# Clean Python caches before signing and packaging
find "$RES_DIR/runtime/python" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# 10. Ad-hoc sign Mach-O binaries bottom-up, then sign the app bundle
step "Ad-hoc signing ComputeFabric.app"
find "$RES_DIR/runtime" -type f \( -name "*.dylib" -o -name "*.so" \) -exec codesign --force --sign - {} \;
codesign --force --sign - "$RES_DIR/runtime/node/bin/node"
for pybin in "$RES_DIR/runtime/python/bin/"python*; do
  if [[ -f "$pybin" ]] && [[ ! -L "$pybin" ]] && file "$pybin" | grep -q "Mach-O"; then
    codesign --force --sign - "$pybin"
  fi
done
codesign --force --sign - "$APP_BUNDLE"

APP_MB="$(du -sm "$APP_BUNDLE" | awk '{print $1}')"
echo "    ComputeFabric.app uncompressed size: ${APP_MB} MB"

# 11. Build compressed .dmg disk image with Applications symlink
step "Creating macOS .dmg installer"
DMG_STAGE="$BUILD_ROOT/dmg-stage"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE"
cp -R "$APP_BUNDLE" "$DMG_STAGE/ComputeFabric.app"
ln -s /Applications "$DMG_STAGE/Applications"

cat > "$DMG_STAGE/README.txt" <<README_EOF
ComputeFabric v${VERSION} for macOS (${ARCH})
================================================

1. Drag "ComputeFabric.app" into the "Applications" folder.
2. Open ComputeFabric from Applications or Spotlight.
   - Note: Because this open-source release is ad-hoc signed rather than Apple
     notarized, macOS Gatekeeper may warn on first launch. If so, right-click
     ComputeFabric.app -> Open (or run once in Terminal):
       xattr -dr com.apple.quarantine /Applications/ComputeFabric.app

CLI & Stopping the Background Server:
  /Applications/ComputeFabric.app/Contents/Resources/bin/computefabric start
  /Applications/ComputeFabric.app/Contents/Resources/bin/computefabric start --lan
  /Applications/ComputeFabric.app/Contents/Resources/bin/computefabric status
  /Applications/ComputeFabric.app/Contents/Resources/bin/computefabric stop

Optional: add the CLI to your PATH in ~/.zshrc:
  export PATH="/Applications/ComputeFabric.app/Contents/Resources/bin:\$PATH"

Docs: https://computefabric.pages.dev/docs
README_EOF

DMG_STABLE="$DIST_DIR/ComputeFabric-Setup-macos-${ARCH}.dmg"
DMG_VERSIONED="$DIST_DIR/ComputeFabric-Setup-${VERSION}-macos-${ARCH}.dmg"
rm -f "$DMG_STABLE" "$DMG_VERSIONED"

hdiutil create \
  -volname "ComputeFabric ${VERSION}" \
  -srcfolder "$DMG_STAGE" \
  -ov \
  -format UDZO \
  "$DMG_STABLE"

cp -f "$DMG_STABLE" "$DMG_VERSIONED"
DMG_SIZE_MB="$(du -m "$DMG_STABLE" | awk '{print $1}')"
echo "    Built: $DMG_STABLE (${DMG_SIZE_MB} MB)"

# 12. End-to-end smoke test: mount DMG, copy app to temp location, launch with isolated PATH
if [[ "$SKIP_SMOKE_TEST" -eq 0 ]]; then
  step "End-to-end DMG mount and isolated-PATH launch smoke test"
  MOUNT_DIR="$(mktemp -d)"
  APP_TEST_DIR="$(mktemp -d)"
  SMOKE_DATA="$(mktemp -d)"
  SMOKE_WS="$(mktemp -d)"
  SMOKE_PORT=19882
  cleanup_smoke() {
    if [[ -x "$APP_TEST_DIR/ComputeFabric.app/Contents/Resources/bin/computefabric" ]]; then
      env -i HOME="$HOME" USER="${USER:-cf}" TMPDIR="${TMPDIR:-/tmp}" PATH="/usr/bin:/bin" CF_DATA_DIR="$SMOKE_DATA" CF_WORKSPACE_DIR="$SMOKE_WS" \
        "$APP_TEST_DIR/ComputeFabric.app/Contents/Resources/bin/computefabric" stop >/dev/null 2>&1 || true
    fi
    hdiutil detach "$MOUNT_DIR" -force >/dev/null 2>&1 || true
    rm -rf "$MOUNT_DIR" "$APP_TEST_DIR" "$SMOKE_DATA" "$SMOKE_WS"
  }
  trap cleanup_smoke EXIT

  hdiutil attach "$DMG_STABLE" -mountpoint "$MOUNT_DIR" -nobrowse -readonly -quiet
  cp -R "$MOUNT_DIR/ComputeFabric.app" "$APP_TEST_DIR/ComputeFabric.app"
  hdiutil detach "$MOUNT_DIR" -quiet

  env -i HOME="$HOME" USER="${USER:-cf}" TMPDIR="${TMPDIR:-/tmp}" PATH="/usr/bin:/bin" CF_DATA_DIR="$SMOKE_DATA" CF_WORKSPACE_DIR="$SMOKE_WS" \
    "$APP_TEST_DIR/ComputeFabric.app/Contents/Resources/bin/computefabric" start --no-browser --port "$SMOKE_PORT" --workspace "$SMOKE_WS"

  curl -fsS "http://127.0.0.1:${SMOKE_PORT}/health" | grep -q '"ok"'
  curl -fsS "http://127.0.0.1:${SMOKE_PORT}/" | grep -qi 'ComputeFabric'

  env -i HOME="$HOME" USER="${USER:-cf}" TMPDIR="${TMPDIR:-/tmp}" PATH="/usr/bin:/bin" CF_DATA_DIR="$SMOKE_DATA" CF_WORKSPACE_DIR="$SMOKE_WS" \
    "$APP_TEST_DIR/ComputeFabric.app/Contents/Resources/bin/computefabric" stop

  cleanup_smoke
  trap - EXIT
  echo "    macOS DMG E2E smoke test PASSED (zero system Python/Node on PATH)"
fi

# 13. Generate SHA256SUMS-macos-<arch>.txt
step "Generating SHA256SUMS-macos-${ARCH}.txt"
(
  cd "$DIST_DIR"
  shasum -a 256 \
    "ComputeFabric-Setup-macos-${ARCH}.dmg" \
    "ComputeFabric-Setup-${VERSION}-macos-${ARCH}.dmg" \
    > "SHA256SUMS-macos-${ARCH}.txt"
)
cat "$DIST_DIR/SHA256SUMS-macos-${ARCH}.txt"

echo ""
echo "===================================================================="
echo " SUCCESS! macOS (${ARCH}) Desktop Setup ready in: $DIST_DIR"
echo "===================================================================="
