#!/usr/bin/env bash
# JaegerAI One-Command Reproducible Setup
# Usage:
#   ./scripts/setup.sh --profile core|business|companion|droid|full [--skip-ui] [--dry-run]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROFILE="full"
DRY_RUN=0
SKIP_UI=0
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
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--profile core|business|companion|droid|full] [--venv PATH] [--skip-ui] [--dry-run]"
      exit 0
      ;;
    *)
      echo "Unknown flag: $1" >&2
      exit 2
      ;;
  esac
done

CORE_PKGS=(
  jaeger-contracts
  jaeger-events
  jaeger-reliability
  jaeger-models
  jaeger-authority
  jaeger-memory
  jaeger-tools
  jaeger-lsp
  jaeger-checkpoints
  jaeger-loop
  jaeger-orchestration
  jaeger-rooms
  jaeger-acp
  jaeger-skills
  jaeger-mcp
  jaeger-macos
  jaeger-cognition
  jaeger-avatar
  jaeger-evals
  jaeger-protocols
  jaeger-gateway
)

BUSINESS_PKGS=(
  jaeger-business
  jaeger-youtube
  jaeger-channels
)

COMPANION_PKGS=(
  jaeger-kokoro-tts
  jaeger-whisper-stt
  jaeger-realtime
  jaeger-vision
  jaeger-embodiment-minecraft
)

DROID_PKGS=(
  jaeger-droid
  jaeger-hardware
  jaeger-wake
  jaeger-choreography
  jaeger-satellite
)

SELECTED=("${CORE_PKGS[@]}")
case "${PROFILE}" in
  # The Gateway imports these lightweight adapters at startup. The portable
  # profile does not need the native MLX/Kokoro and Whisper engine packages.
  core) SELECTED+=("${BUSINESS_PKGS[@]}" jaeger-realtime jaeger-vision jaeger-embodiment-minecraft "${DROID_PKGS[@]}") ;;
  business)  SELECTED+=("${BUSINESS_PKGS[@]}") ;;
  companion) SELECTED+=("${COMPANION_PKGS[@]}") ;;
  droid)     SELECTED+=("${COMPANION_PKGS[@]}" "${DROID_PKGS[@]}") ;;
  full)      SELECTED+=("${BUSINESS_PKGS[@]}" jaeger-realtime jaeger-vision jaeger-embodiment-minecraft "${DROID_PKGS[@]}") ;;
  *)
    echo "Unknown profile: ${PROFILE} (expected core|business|companion|droid|full)" >&2
    exit 2
    ;;
esac

if [[ "${PROFILE}" == "core" ]]; then
  VENV_DIR="${VENV_DIR:-${HOME}/.jaeger/core-venv}"
  STATE_DIR="${JAEGER_STATE_DIR:-${HOME}/.jaeger/core}"
else
  VENV_DIR="${VENV_DIR:-${HOME}/.jaeger/venv}"
  STATE_DIR="${JAEGER_STATE_DIR:-${HOME}/.jaeger}"
fi

echo "[jaeger-setup] Repo:    ${REPO_ROOT}"
echo "[jaeger-setup] Profile: ${PROFILE} (${#SELECTED[@]} modular packages)"
echo "[jaeger-setup] Venv:    ${VENV_DIR}"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  printf '[jaeger-setup] Would install: %s\n' "${SELECTED[*]}"
  exit 0
fi

if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  BOOTSTRAP_PY=""
  for candidate in "${JAEGER_BOOTSTRAP_PYTHON:-python3.12}" python3.11 python3; do
    if command -v "${candidate}" >/dev/null 2>&1 &&
      "${candidate}" -c 'import sys; raise SystemExit(not ((3, 11) <= sys.version_info[:2] < (3, 13)))'; then
      BOOTSTRAP_PY="${candidate}"
      break
    fi
  done
  if [[ -z "${BOOTSTRAP_PY}" ]]; then
    echo "JaegerAI needs Python 3.11 or 3.12. Set JAEGER_BOOTSTRAP_PYTHON to its executable." >&2
    exit 1
  fi
  echo "[jaeger-setup] Creating virtual environment at ${VENV_DIR}..."
  "${BOOTSTRAP_PY}" -m venv "${VENV_DIR}"
fi

PIP="${VENV_DIR}/bin/pip"
PY="${VENV_DIR}/bin/python"

echo "[jaeger-setup] Ensuring base runtime dependencies..."
SETUPTOOLS='setuptools>=68'
if [[ "${PROFILE}" == "companion" || "${PROFILE}" == "droid" ]]; then
  SETUPTOOLS='setuptools>=83'
fi
"${PIP}" install -q "${SETUPTOOLS}" wheel aiohttp httpx pydantic pyyaml mcp

PACKAGE_DIRS=()
for pkg in "${SELECTED[@]}"; do
  pkg_dir="${REPO_ROOT}/packages/${pkg}"
  if [[ -d "${pkg_dir}" ]]; then
    PACKAGE_DIRS+=("${pkg_dir}")
  fi
done
echo "[jaeger-setup] Installing ${#SELECTED[@]} standalone packages..."
WHEEL_DIR="$(mktemp -d)"
trap 'rm -rf "${WHEEL_DIR}"' EXIT
"${PY}" -B "${REPO_ROOT}/scripts/install-packages.py" --no-install --no-build-isolation --wheel-dir "${WHEEL_DIR}" "${PACKAGE_DIRS[@]}"
"${PIP}" install -q "${WHEEL_DIR}"/*.whl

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
  abs)
    pan=$(awk "BEGIN{printf \"%.2f\", $1/3600}")
    tilt=$(awk "BEGIN{printf \"%.2f\", $2/3600}")
    "$BIN" pan "$pan" >/dev/null 2>&1 && "$BIN" tilt "$tilt" >/dev/null 2>&1
    ;;
  zoom)
    z=$(awk "BEGIN{printf \"%.2f\", $1/100}")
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

if [[ "${PROFILE}" == "full" && "${SKIP_UI}" == "0" ]]; then
  "${PY}" -B "${REPO_ROOT}/scripts/build-webui.py"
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
