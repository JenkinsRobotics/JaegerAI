#!/usr/bin/env bash
# JaegerAI One-Command Reproducible Setup
# Usage:
#   ./scripts/setup.sh --profile core|business|companion|droid|full [--skip-ui] [--dry-run]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROFILE="full"
DRY_RUN=0
SKIP_UI=0
PRODUCT=0
VENV_DIR="${JAEGER_VENV:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile)
      PROFILE="${2:-full}"
      shift 2
      ;;
    --venv)
      VENV_DIR="${2:-$VENV_DIR}"
      shift 2
      ;;
    --skip-ui)
      SKIP_UI=1
      shift
      ;;
    --product)
      # End-user install (scripts/install.sh passes it): the release app, not the dev shell.
      PRODUCT=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--profile core|business|companion|droid|full] [--product] [--venv PATH] [--skip-ui] [--dry-run]"
      exit 0
      ;;
    *)
      echo "Unknown flag: $1" >&2
      exit 2
      ;;
  esac
done

if [[ "${PROFILE}" == "core" ]]; then
  VENV_DIR="${VENV_DIR:-${HOME}/.jaeger/core-venv}"
  STATE_DIR="${JAEGER_STATE_DIR:-${HOME}/.jaeger/core}"
else
  VENV_DIR="${VENV_DIR:-${HOME}/.jaeger/venv}"
  STATE_DIR="${JAEGER_STATE_DIR:-${HOME}/.jaeger}"
fi

# Resolve the interpreter before asking it to read the package manifest.
PY="$VENV_DIR/bin/python"
MANIFEST_PY=""
for candidate in "$PY" "${JAEGER_BOOTSTRAP_PYTHON:-python3.12}" python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 &&
    "$candidate" -B -c 'import sys; raise SystemExit(not ((3, 11) <= sys.version_info[:2] < (3, 13)))'; then
    MANIFEST_PY="$candidate"
    break
  fi
done
if [[ -z "$MANIFEST_PY" ]]; then
  echo "JaegerAI needs Python 3.11 or 3.12. Install it and set JAEGER_BOOTSTRAP_PYTHON to its executable, then retry." >&2
  exit 1
fi

PKG_NAMES="$("${MANIFEST_PY}" -B "${REPO_ROOT}/scripts/setup.py" --profile "${PROFILE}" --list-packages)"
read -r -a SELECTED <<< "${PKG_NAMES}"

echo "[jaeger-setup] Repo:    ${REPO_ROOT}"
echo "[jaeger-setup] Profile: ${PROFILE} (${#SELECTED[@]} modular packages)"
[[ "${PRODUCT}" == 1 ]] && echo "[jaeger-setup] Product install: Nexus WebUI build is included (full profile)"
echo "[jaeger-setup] Venv:    ${VENV_DIR}"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  printf '[jaeger-setup] Would install: %s\n' "${SELECTED[*]}"
  exit 0
fi

if [[ "$PROFILE" == full && "$SKIP_UI" == 0 ]] && ! command -v npm >/dev/null 2>&1; then
  echo "Install Node.js and npm (https://nodejs.org), put npm on PATH and retry, or pass --skip-ui for the backend only." >&2
  exit 1
fi

# Preserve the exit status and existing user state on an interrupted install.
trap 'echo "[jaeger-setup] Setup incomplete. Fix the error above and retry the same install command." >&2' ERR
trap 'echo "[jaeger-setup] Setup interrupted. Please retry the same install command." >&2; exit 130' INT
trap 'echo "[jaeger-setup] Setup interrupted. Please retry the same install command." >&2; exit 143' TERM

if [[ ! -x "$PY" ]]; then
  echo "[jaeger-setup] Creating virtual environment at $VENV_DIR..."
  "$MANIFEST_PY" -m venv "$VENV_DIR"
elif [[ "$MANIFEST_PY" != "$PY" ]]; then
  echo "The selected environment needs Python 3.11 or 3.12. Set JAEGER_VENV to a new directory and retry." >&2
  exit 1
fi

# venv creates the interpreter before bootstrapping pip. Resume in place.
if ! "$PY" -m pip --version >/dev/null 2>&1; then
  echo "[jaeger-setup] Restoring pip in $VENV_DIR..."
  "$PY" -m ensurepip --upgrade
fi

echo "[jaeger-setup] Ensuring base runtime dependencies..."
SETUPTOOLS='setuptools>=68'
if [[ "${PROFILE}" == "companion" || "${PROFILE}" == "droid" ]]; then
  SETUPTOOLS='setuptools>=83'
fi
"$PY" -m pip install -q "${SETUPTOOLS}" wheel aiohttp httpx pydantic pyyaml mcp

PACKAGE_DIRS=()
for pkg in "${SELECTED[@]}"; do
  pkg_dir="${REPO_ROOT}/packages/${pkg}"
  PACKAGE_DIRS+=("${pkg_dir}")
done
PACKAGE_DIRS+=("${REPO_ROOT}")
echo "[jaeger-setup] Installing ${#SELECTED[@]} standalone packages + jaeger-ai..."
WHEEL_DIR="$(mktemp -d)"
trap 'rm -rf "${WHEEL_DIR}"' EXIT
"${PY}" -B "${REPO_ROOT}/scripts/install-packages.py" --no-install --no-build-isolation --wheel-dir "${WHEEL_DIR}" "${PACKAGE_DIRS[@]}"
"$PY" -m pip install -q "${WHEEL_DIR}"/*.whl
# Source updates can keep the same version. Refresh only our wheels.
"$PY" -m pip install -q --force-reinstall --no-deps "${WHEEL_DIR}"/*.whl

mkdir -p "${STATE_DIR}"

echo "[jaeger-setup] Seeding verified Day-1 starter skills into ${STATE_DIR}/skills..."
"${PY}" -B -c "from pathlib import Path; from jaeger_skills import ensure_starter_skills; r = ensure_starter_skills(Path('${STATE_DIR}') / 'skills'); print(f\"[jaeger-setup] Starter skills: {len(r['installed'])} installed, {len(r['skipped'])} existing\")"

if [[ "${PROFILE}" == "companion" || "${PROFILE}" == "droid" ]]; then
  MF_SRC="${REPO_ROOT}/packages/jaeger-embodiment-minecraft/src/jaeger_embodiment_minecraft/mineflayer"
  MF_RUNTIME="${STATE_DIR}/runtimes/mineflayer"
  if [[ -d "${MF_SRC}" ]] && command -v npm >/dev/null 2>&1; then
    echo "[jaeger-setup] Provisioning external Mineflayer runtime in ${MF_RUNTIME}..."
    mkdir -p "${MF_RUNTIME}"
    cp -f "${MF_SRC}/package.json" "${MF_SRC}/index.js" "${MF_RUNTIME}/"
    cp -R "${MF_SRC}/lib" "${MF_RUNTIME}/"
    (
      cd "${MF_RUNTIME}"
      if [[ ! -d node_modules/mineflayer ]]; then
        npm install --no-audit --no-fund --silent
      fi
      if [[ -d node_modules/mineflayer-collectblock && ! -f node_modules/mineflayer-collectblock/lib/index.js && -x node_modules/.bin/tsc ]]; then
        (cd node_modules/mineflayer-collectblock && ../node_modules/.bin/tsc --noEmitOnError false --skipLibCheck >/dev/null 2>&1 || true)
      fi
    )
  fi
fi

# Best-effort provisioning of the droid-ptz UVC gimbal driver (Insta360 Link 2).
# host_droid._resolve_droid_ptz() consumes ${STATE_DIR}/droid/bin/droid-ptz, so the
# installer is the only missing link between a fresh setup and live gimbal control.
# Non-fatal by design: setup must succeed on machines without the camera or network.
provision_droid_ptz() {
  local droid_bin="${STATE_DIR}/droid/bin"
  local linkcam_url="${JAEGER_LINKCAM_CLI_URL:-https://raw.githubusercontent.com/fmontes/linkcam/main/bin/linkcam-cli}"
  local clone_url="${JAEGER_LINKCAM_REPO:-https://github.com/fmontes/linkcam.git}"
  mkdir -p "${droid_bin}" 2>/dev/null || return 1
  echo "[jaeger-setup] Provisioning droid-ptz gimbal driver into ${droid_bin}..."
  if [[ ! -x "${droid_bin}/linkcam-cli" ]]; then
    if command -v curl >/dev/null 2>&1; then
      # linkcam ships prebuilt universal binaries in bin/, so no compile is needed.
      if curl -fsSL --connect-timeout 10 "${linkcam_url}" -o "${droid_bin}/linkcam-cli" 2>/dev/null; then
        chmod +x "${droid_bin}/linkcam-cli" 2>/dev/null || true
      else
        rm -f "${droid_bin}/linkcam-cli"
      fi
    fi
    if [[ ! -x "${droid_bin}/linkcam-cli" ]] && command -v git >/dev/null 2>&1; then
      # Fallback: clone the repo and use its committed prebuilt binary.
      local clone_dir
      clone_dir="$(mktemp -d "${TMPDIR:-/tmp}/jaeger-linkcam.XXXXXX")" || return 1
      if git clone --depth 1 "${clone_url}" "${clone_dir}" >/dev/null 2>&1 \
         && [[ -f "${clone_dir}/bin/linkcam-cli" ]]; then
        cp -f "${clone_dir}/bin/linkcam-cli" "${droid_bin}/linkcam-cli" 2>/dev/null || true
        chmod +x "${droid_bin}/linkcam-cli" 2>/dev/null || true
      fi
      rm -rf "${clone_dir}" 2>/dev/null || true
    fi
  fi
  if [[ ! -x "${droid_bin}/linkcam-cli" ]]; then
    echo "[jaeger-setup] Skipping droid-ptz shim: linkcam-cli unavailable (offline?); gimbal falls back to linkctl."
    return 0
  fi
  # droid-ptz shim: translate host_droid's droid-ptz CLI into linkcam-cli calls.
  # Contract: droid-ptz abs <pan_arcsec> <tilt_arcsec> | droid-ptz zoom <100-400> | droid-ptz info
  cat > "${droid_bin}/droid-ptz" <<'SHIM' || return 1
#!/bin/sh
# Jaeger shim: translate host_droid's droid-ptz CLI into linkcam-cli calls
# droid-ptz abs <pan_arcsec> <tilt_arcsec> | droid-ptz zoom <100-400> | droid-ptz info
BIN="$(dirname "$0")/linkcam-cli"
cmd="${1:-}"; shift 2>/dev/null || true
case "$cmd" in
  abs)
    pan=$(awk -v value="$1" 'BEGIN {printf "%.2f", value / 3600}')
    tilt=$(awk -v value="$2" 'BEGIN {printf "%.2f", value / 3600}')
    "$BIN" pan "$pan" >/dev/null 2>&1 && "$BIN" tilt "$tilt" >/dev/null 2>&1
    ;;
  zoom)
    z=$(awk -v value="$1" 'BEGIN {printf "%.2f", value / 100}')
    "$BIN" zoom "$z" >/dev/null 2>&1
    ;;
  info)
    "$BIN" status --json 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    print(json.dumps({"ok": False})); sys.exit(0)
if not isinstance(d, dict):
    print(json.dumps({"ok": False})); sys.exit(0)
def num(*keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    return None
pan_u, tilt_u = num("panUnits"), num("tiltUnits")
if pan_u is not None and tilt_u is not None:
    pan_arcsec, tilt_arcsec = int(round(pan_u)), int(round(tilt_u))
else:
    pan = num("pan", "pan_deg", "panDeg")
    tilt = num("tilt", "tilt_deg", "tiltDeg")
    if pan is None or tilt is None:
        print(json.dumps({"ok": False})); sys.exit(0)
    pan_arcsec, tilt_arcsec = int(round(pan * 3600)), int(round(tilt * 3600))
zoom = num("zoom", "zoom_cur", "zoomCur")
zoom_cur = int(round(zoom * 100)) if zoom is not None else 100
print(json.dumps({"ok": True, "pantilt_cur": [pan_arcsec, tilt_arcsec], "zoom_cur": zoom_cur}))
' 2>/dev/null || echo '{"ok":false}'
    ;;
  *) echo '{"ok":false,"error":"unknown cmd"}' >&2; exit 1 ;;
esac
SHIM
  chmod +x "${droid_bin}/droid-ptz" 2>/dev/null || return 1
  echo "[jaeger-setup] droid-ptz shim installed at ${droid_bin}/droid-ptz"
  return 0
}

if [[ "${PROFILE}" == "droid" ]]; then
  provision_droid_ptz || echo "[jaeger-setup] droid-ptz provisioning skipped (best-effort, non-fatal)."
fi

# Nexus is the only web UI: scripts/build-webui.py stages frontend/nexus in the
# external JAEGER_UI_CACHE, runs npm ci + npm run build and publishes dist.
if [[ "$PROFILE" == "full" && "$SKIP_UI" == "0" ]]; then
  "${PY}" -B "${REPO_ROOT}/scripts/build-webui.py" --cache-only
fi

echo "[jaeger-setup] Running jaeger doctor..."
"${PY}" -B "${REPO_ROOT}/scripts/doctor.py"
echo "[jaeger-setup] Done! First-run commands:"
if [[ "${PROFILE}" == "core" ]]; then
  echo "  ./jaeger core                  # Boot portable Core Gateway"
else
  echo "  ./jaeger start                 # Boot Gateway (:33418)"
fi
echo "  ./jaeger onboard               # 30-second Day-1 setup (name, hybrid models & first goal)"
echo "  ./jaeger model routing         # Configure cloud + local hybrid model tiers"
echo "  ./jaeger channels setup        # Optional: connect Telegram, Discord, Slack, or iMessage"
