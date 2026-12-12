#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPYCACHEPREFIX="${HOME}/.cache/jaeger/pycache"
STANDALONE_SRC_PATHS="${REPO_ROOT}/packages/jaeger-contracts/src:${REPO_ROOT}/packages/jaeger-models/src:${REPO_ROOT}/packages/jaeger-tools/src:${REPO_ROOT}/packages/jaeger-loop/src:${REPO_ROOT}/packages/jaeger-memory/src:${REPO_ROOT}/packages/jaeger-authority/src:${REPO_ROOT}/packages/jaeger-orchestration/src:${REPO_ROOT}/packages/jaeger-reliability/src:${REPO_ROOT}/packages/jaeger-events/src:${REPO_ROOT}/packages/jaeger-gateway/src:${REPO_ROOT}/packages/jaeger-acp/src:${REPO_ROOT}/packages/jaeger-rooms/src:${REPO_ROOT}/packages/jaeger-mcp/src:${REPO_ROOT}/packages/jaeger-macos/src:${REPO_ROOT}/packages/jaeger-lsp/src:${REPO_ROOT}/packages/jaeger-checkpoints/src:${REPO_ROOT}/packages/jaeger-skills/src:${REPO_ROOT}/packages/jaeger-cognition/src:${REPO_ROOT}/packages/jaeger-avatar/src:${REPO_ROOT}/packages/jaeger-business/src:${REPO_ROOT}/packages/jaeger-youtube/src:${REPO_ROOT}/packages/jaeger-channels/src:${REPO_ROOT}/packages/jaeger-embodiment-minecraft/src:${REPO_ROOT}/packages/jaeger-hardware/src:${REPO_ROOT}/packages/jaeger-droid/src:${REPO_ROOT}/packages/jaeger-wake/src:${REPO_ROOT}/packages/jaeger-choreography/src:${REPO_ROOT}/packages/jaeger-satellite/src:${REPO_ROOT}/packages/jaeger-realtime/src:${REPO_ROOT}/packages/jaeger-vision/src:${REPO_ROOT}/packages/jaeger-evals/src:${REPO_ROOT}/packages/jaeger-protocols/src"
export PYTHONPATH="${STANDALONE_SRC_PATHS}:${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

VENV_DIR="${JAEGER_VENV:-${HOME}/.jaeger/venv}"
[[ "$VENV_DIR" == /* ]] || VENV_DIR="$PWD/$VENV_DIR"
VENV_PY="$VENV_DIR/bin/python"
DEVTOOLS_DIR="${JAEGER_DEVTOOLS_DIR:-${REPO_ROOT}/../jaeger-devtools}"
[[ "$DEVTOOLS_DIR" == /* ]] || DEVTOOLS_DIR="$PWD/$DEVTOOLS_DIR"
RAW_TARGET="${1:-all}"
TARGET="${RAW_TARGET#--}"

case "$TARGET" in
  all|backend|evals|full|devtools|workbench-ui)
    if [[ ! -d "$REPO_ROOT/dev" ]]; then
      echo "[verify] This check requires dev/. Source archives omit it. Use git clone and follow Development in README.md." >&2
      exit 2
    fi
    ;;
esac

check_developer_packages() {
  "${VENV_PY}" -B -c '
import sys
from importlib.util import find_spec
missing = [name for name in sys.argv[1:] if find_spec(name.replace("-", "_")) is None]
if missing:
    print(f"[verify] Missing developer packages in {sys.executable}: " + ", ".join(missing), file=sys.stderr)
    print("[verify] Follow Development in README.md to prepare a separate JAEGER_VENV.", file=sys.stderr)
    sys.exit(2)
' "$@"
}

case "$TARGET" in
  evals|voice)         check_developer_packages pytest ;;
  all|backend)         check_developer_packages pytest pytest-asyncio ;;
  full|devtools)       check_developer_packages pytest pytest-asyncio playwright ;;
  workbench-ui)        check_developer_packages playwright ;;
esac

run_evals() {
  cd "$REPO_ROOT"
  echo "=== [EVALS & FITNESS] Behavioral Consistency (60 cases) + Architecture Fitness + Stage 0 Gates + Layering + Hygiene ==="
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/check_health.py"
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/gen_gateway_contracts.py" --check
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/prompt_surface.py" check
  "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider \
    packages/jaeger-evals/tests \
    packages/jaeger-gateway/tests/test_contract_codegen.py \
    dev/tests/test_code_health_ratchet.py \
    dev/tests/test_prompt_surface.py \
    dev/tests/test_architecture_fitness.py \
    dev/tests/test_package_layering.py \
    dev/tests/test_personal_data_hygiene.py \
    dev/tests/test_ci_hygiene.py
  if [[ -x "$VENV_DIR/bin/ruff" ]]; then
    "$VENV_DIR/bin/ruff" check --no-cache --select E9,F63,F7,F82 "${REPO_ROOT}"
  fi
}

run_backend() {
  cd "$REPO_ROOT"
  echo "=== [BACKEND] Standalone Python Packages + E2E + Layering + Hygiene ==="
  "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider \
    packages/jaeger-contracts/tests \
    packages/jaeger-models/tests \
    packages/jaeger-tools/tests \
    packages/jaeger-loop/tests \
    packages/jaeger-memory/tests \
    packages/jaeger-authority/tests \
    packages/jaeger-orchestration/tests \
    packages/jaeger-reliability/tests \
    packages/jaeger-events/tests \
    packages/jaeger-gateway/tests \
    packages/jaeger-acp/tests \
    packages/jaeger-rooms/tests \
    packages/jaeger-mcp/tests \
    packages/jaeger-macos/tests \
    packages/jaeger-lsp/tests \
    packages/jaeger-checkpoints/tests \
    packages/jaeger-skills/tests \
    packages/jaeger-cognition/tests \
    packages/jaeger-avatar/tests \
    packages/jaeger-business/tests \
    packages/jaeger-youtube/tests \
    packages/jaeger-channels/tests \
    packages/jaeger-embodiment-minecraft/tests \
    packages/jaeger-hardware/tests \
    packages/jaeger-droid/tests \
    packages/jaeger-wake/tests \
    packages/jaeger-choreography/tests \
    packages/jaeger-satellite/tests \
    packages/jaeger-realtime/tests \
    packages/jaeger-vision/tests \
    packages/jaeger-evals/tests \
    packages/jaeger-protocols/tests \
    dev/tests dev/benchmark
  run_voice_contracts
}

run_voice_contracts() {
  cd "$REPO_ROOT"
  local voice_src="${REPO_ROOT}/packages/jaeger-kokoro-tts:${REPO_ROOT}/packages/jaeger-whisper-stt"
  PYTHONPATH="${voice_src}:${PYTHONPATH}" "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib \
    packages/jaeger-kokoro-tts/jaeger_kokoro_tts/tests/test_module_contract.py \
    packages/jaeger-whisper-stt/jaeger_whisper_stt/tests/test_module_contract.py
}

uses_retired_frontend() {
  local script="$1" referenced
  # The old Playwright swarm builds routes by appending paths to a bare origin.
  local retired='jaeger_ai/interfaces/(studio|nexus)([^[:alnum:]_]|$)|https?://(127\.0\.0\.1|localhost|\[::1\]):879[89]([^[:digit:]]|$)'
  if grep -Eq "$retired" "$script"; then return 0; fi
  # Some versions of hard_prod_test.sh embed the legacy check indirectly.
  for referenced in verify_event_contract.py tab_a11y_audit.mjs ui_ux_torture_swarm.mjs; do
    if grep -Fq "$referenced" "$script" && [[ -f "${DEVTOOLS_DIR}/scripts/$referenced" ]] &&
       grep -Eq "$retired" "${DEVTOOLS_DIR}/scripts/$referenced"; then
      return 0
    fi
  done
  return 1
}

run_external_devtools() {
  local selection="$1" script ran=0
  for script in verify_event_contract.py hard_prod_test.sh; do
    local path="${DEVTOOLS_DIR}/scripts/$script"
    if [[ ! -f "$path" ]]; then continue; fi
    if [[ "$script" == hard_prod_test.sh && "${JAEGER_VERIFY_SKIP_TORTURE:-0}" == 1 ]]; then
      echo "[verify] Explicitly omitted hard_prod_test.sh (JAEGER_VERIFY_SKIP_TORTURE=1)."
      continue
    fi
    if [[ "$selection" == compatible ]] && uses_retired_frontend "$path"; then
      echo "[verify] Skipping $script targeting retired Studio/Nexus. Used the in-repo event proof. External QA remains unverified."
      continue
    fi
    echo "[verify] Running external $script"
    ran=1
    if [[ "$script" == verify_event_contract.py ]]; then
      "${VENV_PY}" -B "$path"
    else
      bash "$path"
    fi
  done
  if [[ "$ran" == 0 ]]; then
    echo "[verify] No external QA checks ran. Select the exact external checkout with JAEGER_DEVTOOLS_DIR."
    if [[ "$selection" == explicit ]]; then return 1; fi
  fi
}

run_devtools() {
  echo "=== [DEVTOOLS] Current workbench and canonical Gateway event contract ==="
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/gen_gateway_contracts.py" --check
  (cd "${REPO_ROOT}"; "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider \
    packages/jaeger-gateway/tests/test_canonical_ws.py packages/jaeger-gateway/tests/test_event_audience.py)
  "${VENV_PY}" -B "${REPO_ROOT}/dev/scripts/check_workbench_events.py"
  if [[ -n "${JAEGER_VERIFY_UI_CACHE:-}" ]]; then
    run_installed_workbench
  else
    echo "[verify] Installed keyboard and restart checks not run. Set JAEGER_VERIFY_UI_CACHE to the isolated web cache and JAEGER_VERIFY_INSTALL_VENV to the matching runtime."
  fi
  run_external_devtools compatible
}

run_installed_workbench() {
  : "${JAEGER_VERIFY_UI_CACHE:?Set JAEGER_VERIFY_UI_CACHE to the isolated installed web cache}"
  "${VENV_PY}" -B "${REPO_ROOT}/dev/scripts/check_workbench_chat.py" \
    --root "${REPO_ROOT}" --venv "${JAEGER_VERIFY_INSTALL_VENV:-$VENV_DIR}" --cache "${JAEGER_VERIFY_UI_CACHE}"
}

case "${TARGET}" in
  evals)    run_evals ;;
  backend)  run_backend ;;
  voice)    run_voice_contracts ;;
  frontend)
    "${VENV_PY}" -B "${REPO_ROOT}/scripts/build-webui.py" --verify
    ;;
  devtools) run_devtools ;;
  external-devtools) run_external_devtools explicit ;;
  workbench-ui) run_installed_workbench ;;
  all)
    run_evals
    run_backend
    ;;
  full)
    run_evals
    run_backend
    run_devtools
    ;;
  *)        echo "Usage: $0 [all|evals|backend|voice|frontend|devtools|external-devtools|workbench-ui|full|--evals|--full]"; exit 2 ;;
esac
