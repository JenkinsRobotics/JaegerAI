#!/usr/bin/env bash
# Signed macOS release pipeline for JaegerAI.app (Developer ID + Notarization + Stapling).
# Never fakes signing or notarization; exits with status 2 if Developer ID is absent.
set -euo pipefail

MODE="release"
GATEWAY_URL="${JAEGER_GATEWAY_URL:-http://127.0.0.1:33418/}"
OUT_DIR="${JAEGER_RELEASE_OUT:-/tmp/jaeger-macos-release}"

usage() {
  cat <<'USAGE'
Usage: dev/scripts/macos_release.sh [--detect | --dry-run] [--out <dir>]

Options:
  --detect    Read-only check for a Developer ID Application certificate.
  --dry-run   Run identity detection and print the exact build/sign/notarize/staple
              commands without modifying anything or submitting to Apple.
  --out DIR   Output directory for release artifacts (default: /tmp/jaeger-macos-release).
  -h, --help  Show this help.

Environment variables (no secrets are stored in this repo):
  JAEGER_NOTARY_PROFILE       Keychain profile name created with xcrun notarytool store-credentials.
  JAEGER_MACOS_FEED_URL       Optional Sparkle appcast URL injected into SUFeedURL.
  JAEGER_MACOS_PUBLIC_ED_KEY  Optional base64 Ed25519 public key injected into SUPublicEDKey.
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --detect)  MODE="detect"; shift ;;
    --dry-run) MODE="dry-run"; shift ;;
    --out)     OUT_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 64 ;;
  esac
done

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON_BIN="${JAEGER_PYTHON:-$HOME/.jaeger/venv/bin/python}"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

echo "==> Checking codesigning identities (read-only)"
IDENTITIES="$(/usr/bin/security find-identity -v -p codesigning 2>&1 || true)"
echo "$IDENTITIES"

DEV_ID_LINE="$(printf '%s\n' "$IDENTITIES" | grep -E '^[[:space:]]*[0-9]+\)[[:space:]]+[0-9A-Fa-f]{40}[[:space:]]+"Developer ID Application:' | head -n 1 || true)"

if [[ -z "$DEV_ID_LINE" ]]; then
  echo ""
  echo "STATUS: needs Matthew's Developer ID certificate (no 'Developer ID Application' identity found in keychain)"
  if [[ "$MODE" == "dry-run" ]]; then
    echo ""
    echo "==> Dry-run pipeline steps (would run once Developer ID Application certificate is installed):"
    echo "  1. Build + sign with hardened runtime, entitlements, and --timestamp:"
    echo "     JAEGER_MACOS_SIGN_IDENTITY=<DEV_ID_SHA1> JAEGER_MACOS_SIGN_TIMESTAMP=1 \\"
    echo "     JAEGER_MACOS_FEED_URL=\"\${JAEGER_MACOS_FEED_URL:-}\" \\"
    echo "     JAEGER_MACOS_PUBLIC_ED_KEY=\"\${JAEGER_MACOS_PUBLIC_ED_KEY:-}\" \\"
    echo "     $PYTHON_BIN -c 'from pathlib import Path; from jaeger_ai.macos_app import build_app; print(build_app(\"$GATEWAY_URL\", Path(\"$OUT_DIR\"), timestamp=True))'"
    echo "  2. Verify signature:"
    echo "     /usr/bin/codesign --verify --deep --strict --verbose=2 <APP_PATH>"
    echo "  3. Archive for notarization:"
    echo "     /usr/bin/ditto -c -k --keepParent <APP_PATH> \"$OUT_DIR/JaegerAI.zip\""
    echo "  4. Submit to Apple notary service (requires JAEGER_NOTARY_PROFILE env var):"
    echo "     xcrun notarytool submit \"$OUT_DIR/JaegerAI.zip\" --keychain-profile \"\$JAEGER_NOTARY_PROFILE\" --wait"
    echo "  5. Staple notarization ticket:"
    echo "     xcrun stapler staple <APP_PATH>"
    echo "  6. Gatekeeper assessment:"
    echo "     /usr/sbin/spctl --assess --type execute --verbose=4 <APP_PATH>"
  fi
  exit 2
fi

DEV_ID_SHA1="$(printf '%s\n' "$DEV_ID_LINE" | awk '{print $2}')"
DEV_ID_NAME="$(printf '%s\n' "$DEV_ID_LINE" | sed -E 's/^[^"]*"([^"]+)".*$/\1/')"
echo "Found Developer ID: $DEV_ID_NAME ($DEV_ID_SHA1)"

if [[ "$MODE" == "detect" ]]; then
  echo "STATUS: Developer ID certificate ready ($DEV_ID_SHA1)"
  exit 0
fi

if [[ "$MODE" == "dry-run" ]]; then
  echo "==> Dry-run: would build, sign with $DEV_ID_SHA1 (--options runtime --timestamp), verify, notarize with \$JAEGER_NOTARY_PROFILE, staple, and spctl --assess."
  exit 0
fi

if [[ -z "${JAEGER_NOTARY_PROFILE:-}" ]]; then
  echo "ERROR: JAEGER_NOTARY_PROFILE is not set. Create a keychain profile with 'xcrun notarytool store-credentials' and pass its name via JAEGER_NOTARY_PROFILE." >&2
  exit 3
fi

PKG_PATHS=""
for src_dir in "$REPO_ROOT"/packages/*/src; do
  if [[ -d "$src_dir" ]]; then
    PKG_PATHS="${PKG_PATHS:+$PKG_PATHS:}$src_dir"
  fi
done

echo "==> Building and signing JaegerAI.app with Developer ID ($DEV_ID_SHA1)"
APP_PATH="$(
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH="$REPO_ROOT${PKG_PATHS:+:$PKG_PATHS}" \
  JAEGER_MACOS_SIGN_IDENTITY="$DEV_ID_SHA1" \
  JAEGER_MACOS_SIGN_TIMESTAMP=1 \
  "$PYTHON_BIN" -c "from pathlib import Path; from jaeger_ai.macos_app import build_app; print(build_app('$GATEWAY_URL', Path('$OUT_DIR'), timestamp=True))"
)"
echo "Built: $APP_PATH"

echo "==> Verifying code signature"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$APP_PATH"

ZIP_PATH="$OUT_DIR/JaegerAI.zip"
rm -f "$ZIP_PATH"
echo "==> Archiving for notarization: $ZIP_PATH"
/usr/bin/ditto -c -k --keepParent "$APP_PATH" "$ZIP_PATH"

echo "==> Submitting to Apple notary service (profile: $JAEGER_NOTARY_PROFILE)"
xcrun notarytool submit "$ZIP_PATH" --keychain-profile "$JAEGER_NOTARY_PROFILE" --wait

echo "==> Stapling notarization ticket"
xcrun stapler staple "$APP_PATH"

echo "==> Running Gatekeeper assessment"
/usr/sbin/spctl --assess --type execute --verbose=4 "$APP_PATH"

echo "STATUS: signed, notarized, stapled, and Gatekeeper-verified at $APP_PATH"

