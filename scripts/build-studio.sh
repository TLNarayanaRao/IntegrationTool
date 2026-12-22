#!/usr/bin/env bash
# Build MINA Studio for macOS or Linux. Windows uses scripts/build-studio.ps1.
#
#   scripts/build-studio.sh mac   [--version 2.4.0] [--dir]   # .dmg and .zip for this Mac's architecture
#   scripts/build-studio.sh linux [--version 2.4.0] [--dir]   # .AppImage, .deb and .rpm
#
# Run on the target system: macOS builds need a Mac (arm64 or x64; build each
# architecture on its own machine), Linux builds need Linux (x64 or arm64).
# Prerequisites: Node.js 22+ with npm 10+, Python 3.11 (python3.11 on PATH or
# MINA_BUILD_PYTHON), a complete OpenJDK 17+ (MINA_JAVA_HOME or JAVA_HOME),
# cmake, a C compiler and OpenSSL headers (for AMQP 1.0), and unixODBC (for the
# SQL Server/ODBC driver; it is bundled into the app). Linux .rpm also needs `rpm`.
#   Ubuntu/Debian: apt install cmake build-essential libssl-dev unixodbc-dev rpm
#   macOS:         brew install cmake openssl@3 unixodbc
#
# macOS signing and notarization use electron-builder's variables: CSC_LINK,
# CSC_KEY_PASSWORD, APPLE_ID, APPLE_APP_SPECIFIC_PASSWORD, APPLE_TEAM_ID.
# Without them the build is unsigned (set CSC_IDENTITY_AUTO_DISCOVERY=false)
# and Gatekeeper blocks it on other Macs until it is signed.
set -euo pipefail

platform="${1:-}"
shift || true
case "$platform" in mac|linux) ;; *) echo "Usage: $0 mac|linux [--version X.Y.Z] [--dir]" >&2; exit 2 ;; esac
version="${MINA_VERSION:-}"
dir_only=0
while [ $# -gt 0 ]; do
  case "$1" in
    --version) version="$2"; shift 2 ;;
    --dir) dir_only=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
if [ "$platform" = mac ] && [ "$(uname -s)" != Darwin ]; then echo "macOS builds must run on macOS." >&2; exit 2; fi
if [ "$platform" = linux ] && [ "$(uname -s)" != Linux ]; then echo "Linux builds must run on Linux." >&2; exit 2; fi

root="$(cd "$(dirname "$0")/.." && pwd)"
frontend="$root/frontend"
backend="$root/backend"
step() { printf '\n==> %s\n' "$*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

if [ -z "$version" ]; then version="$(node -p "require('$frontend/package.json').version")"; fi
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$ ]] \
  || fail "Version '$version' is not valid semantic versioning."

# ---------------------------------------------------------------- JDK
java_home="${MINA_JAVA_HOME:-${JAVA_HOME:-}}"
if [ -z "$java_home" ] && command -v javac >/dev/null; then
  java_home="$(javac -J-XshowSettings:properties -version 2>&1 | sed -n 's/^ *java\.home = //p' | head -1)"
fi
[ -n "$java_home" ] || fail "Install a complete OpenJDK 17+ and set MINA_JAVA_HOME."
for relative in release bin/java bin/javac bin/jlink; do
  [ -f "$java_home/$relative" ] || fail "Incomplete JDK at '$java_home' (missing $relative)."
done
java_major="$(sed -n 's/^JAVA_VERSION="\([0-9]*\).*/\1/p' "$java_home/release")"
[ "${java_major:-0}" -ge 17 ] || fail "JDK 17+ is required; found '$java_home'."
echo "Using JDK: $java_home"

# ---------------------------------------------------------------- npm
cd "$frontend"
[ -d node_modules/electron ] || fail "Run npm ci in frontend first."
# package.json points electronDist at node_modules/electron/dist. Electron's own
# install step fills it, but npm can skip it (cached tree, --ignore-scripts).
if [ ! -d node_modules/electron/dist ]; then
  echo "Downloading the Electron runtime for this platform"
  node node_modules/electron/install.js || fail "Could not download the Electron runtime (node_modules/electron/install.js)."
  [ -d node_modules/electron/dist ] || fail "Electron runtime still missing in node_modules/electron/dist."
fi
step "npm dependency vulnerability audit"
npm run audit:deps || fail "npm audit found vulnerabilities. Fix or override the reported package; see docs/BUILDING_AND_DISTRIBUTION.md."
step "Frontend production build"
npm run build
[ -f dist/index.html ] || fail "Frontend build did not produce dist/index.html."
grep -oE '(src|href)="/assets/[^"]+"' dist/index.html | sed -E 's/.*"\/(assets\/[^"]+)"/\1/' | while read -r asset; do
  [ -f "dist/$asset" ] || fail "Frontend entry point references a missing asset '$asset'."
done

# ---------------------------------------------------------------- Java bridge
step "Java connector bridge"
bridge="$root/java-bridge/build"
rm -rf "$bridge/classes"
mkdir -p "$bridge/classes"
"$java_home/bin/javac" -encoding UTF-8 -d "$bridge/classes" "$root/java-bridge/src/com/mina/bridge/MinaJavaBridge.java"
if [ -d "$bridge/runtime" ]; then
  # Stop only a JVM started from this exact build folder (a debug session can leave one running).
  pkill -f "^$bridge/runtime/bin/java " 2>/dev/null || true
  rm -rf "$bridge/runtime"
fi
"$java_home/bin/jlink" --add-modules java.base,java.desktop,java.sql,java.naming,java.logging,java.management,java.security.jgss,java.xml,jdk.crypto.ec,jdk.naming.dns \
  --strip-debug --no-header-files --no-man-pages --output "$bridge/runtime"

# ---------------------------------------------------------------- Python runtime
step "Python 3.11 packaging environment"
venv="$backend/build/.venv311-$platform"
python="$venv/bin/python"
if [ ! -x "$python" ]; then
  creator="${MINA_BUILD_PYTHON:-python3.11}"
  command -v "$creator" >/dev/null || fail "Python 3.11 not found. Install it or set MINA_BUILD_PYTHON."
  "$creator" -m venv "$venv"
fi
[ "$("$python" -c 'import sys;print(f"{sys.version_info[0]}.{sys.version_info[1]}")')" = 3.11 ] || fail "The packaging environment must use Python 3.11."
cd "$backend"
"$python" -m pip install --upgrade -r requirements-build.txt
"$python" -m pip install -r requirements.txt -r requirements-desktop-posix.txt
"$python" "$root/scripts/verify-web-dependencies.py"
"$python" "$root/scripts/verify-runtime-dependencies.py"
compliance="$root/compliance/generated/runtime"
"$python" "$root/scripts/build-compliance.py" --output "$compliance" --python --fetch-sources --java-home "$java_home"
"$python" -m compileall -q app run_sidecar.py
"$python" -c "import app.main; print('Backend application package import passed')"

step "Runtime executables"
# PyInstaller --add-data uses ':' on macOS and Linux (';' on Windows).
common=(--noconfirm --clean --add-data "$backend/app:app" --paths "$backend" --hidden-import app.main
  --hidden-import ibm_db --hidden-import ibm_db_dbi --collect-submodules app --collect-submodules databricks)
"$python" -m PyInstaller "${common[@]}" --name MINARuntime --add-data "$frontend/dist:frontend/dist" run_sidecar.py
"$python" -m PyInstaller "${common[@]}" --name MINAWorker run_deployment.py
for name in MINARuntime MINAWorker; do
  out="$backend/dist/$name"
  [ -x "$out/$name" ] || fail "$name executable was not created."
  mkdir -p "$out/java-bridge" "$out/legal"
  cp -R "$bridge/classes" "$bridge/runtime" "$out/java-bridge/"
  cp -R "$compliance/." "$out/legal/"
  "$python" "$root/scripts/artifact-sbom.py" "$out" --output "$out/legal/SBOM.artifact.cdx.json"
done
"$python" "$root/scripts/smoke-test-packaged-runtime.py" "$backend/dist/MINARuntime/MINARuntime"

# ---------------------------------------------------------------- Electron package
step "Desktop icons"
cd "$frontend"
node scripts/build-desktop-icons.mjs
if [ "$platform" = mac ]; then
  # iconutil exists only on macOS; it turns the PNG set into build/icon.icns.
  iconset="$(mktemp -d)/icon.iconset"
  mkdir -p "$iconset"
  for size in 16 32 128 256 512; do
    cp "build/icons/${size}x${size}.png" "$iconset/icon_${size}x${size}.png"
    double=$((size * 2))
    [ -f "build/icons/${double}x${double}.png" ] && cp "build/icons/${double}x${double}.png" "$iconset/icon_${size}x${size}@2x.png"
  done
  iconutil -c icns "$iconset" -o build/icon.icns
fi

step "MINA Studio $version ($platform)"
export MINA_VERSION="$version"
if [ "$platform" = mac ]; then
  arch="$(uname -m)"; [ "$arch" = x86_64 ] && arch=x64
  targets=(--mac dmg zip "--$arch"); [ "$dir_only" = 1 ] && targets=(--mac dir "--$arch")
  # Notarize only when Apple credentials are supplied (unsigned local builds skip it).
  if [ -n "${APPLE_TEAM_ID:-}" ] && { [ -n "${APPLE_APP_SPECIFIC_PASSWORD:-}" ] || [ -n "${APPLE_API_KEY:-}" ]; }; then
    targets+=("-c.mac.notarize=true")
  fi
else
  # .deb and .rpm must name a project homepage (Debian "Homepage" field).
  # Supply your organization's URL; without one only the AppImage is built.
  if [ -n "${MINA_HOMEPAGE:-}" ]; then
    targets=(--linux AppImage deb rpm "-c.extraMetadata.homepage=$MINA_HOMEPAGE")
  else
    echo "MINA_HOMEPAGE is not set: building the AppImage only (.deb/.rpm need a project homepage URL)."
    targets=(--linux AppImage)
  fi
  [ "$dir_only" = 1 ] && targets=(--linux dir)
fi
npx electron-builder "${targets[@]}" "-c.extraMetadata.version=$version"

if [ "$platform" = linux ]; then payload="release/linux-unpacked"; else payload="$(ls -d release/mac*/"MINA Studio.app" | head -1)/Contents/Resources"; fi
[ -d "$payload" ] || fail "Packaged app not found under release/."
"$python" "$root/scripts/artifact-sbom.py" "$payload" --output "$root/frontend/release/SBOM.software.cdx.json" --version "$version" --software-only
step "Done"
ls -1 release | grep -E "MINAStudio-$version" || true
