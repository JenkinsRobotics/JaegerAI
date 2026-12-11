#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPYCACHEPREFIX="${HOME}/.cache/jaeger/pycache"
STANDALONE_SRC_PATHS="${REPO_ROOT}/packages/jaeger-contracts/src:${REPO_ROOT}/packages/jaeger-models/src:${REPO_ROOT}/packages/jaeger-tools/src:${REPO_ROOT}/packages/jaeger-loop/src:${REPO_ROOT}/packages/jaeger-memory/src:${REPO_ROOT}/packages/jaeger-authority/src:${REPO_ROOT}/packages/jaeger-orchestration/src:${REPO_ROOT}/packages/jaeger-reliability/src:${REPO_ROOT}/packages/jaeger-events/src:${REPO_ROOT}/packages/jaeger-gateway/src:${REPO_ROOT}/packages/jaeger-acp/src:${REPO_ROOT}/packages/jaeger-rooms/src:${REPO_ROOT}/packages/jaeger-mcp/src:${REPO_ROOT}/packages/jaeger-macos/src:${REPO_ROOT}/packages/jaeger-lsp/src:${REPO_ROOT}/packages/jaeger-checkpoints/src:${REPO_ROOT}/packages/jaeger-skills/src:${REPO_ROOT}/packages/jaeger-cognition/src:${REPO_ROOT}/packages/jaeger-avatar/src:${REPO_ROOT}/packages/jaeger-business/src:${REPO_ROOT}/packages/jaeger-youtube/src:${REPO_ROOT}/packages/jaeger-channels/src:${REPO_ROOT}/packages/jaeger-embodiment-minecraft/src:${REPO_ROOT}/packages/jaeger-hardware/src:${REPO_ROOT}/packages/jaeger-droid/src:${REPO_ROOT}/packages/jaeger-wake/src:${REPO_ROOT}/packages/jaeger-choreography/src:${REPO_ROOT}/packages/jaeger-satellite/src:${REPO_ROOT}/packages/jaeger-realtime/src:${REPO_ROOT}/packages/jaeger-vision/src:${REPO_ROOT}/packages/jaeger-evals/src:${REPO_ROOT}/packages/jaeger-protocols/src"
export PYTHONPATH="${STANDALONE_SRC_PATHS}:${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

VENV_PY="${JAEGER_VENV:-${HOME}/.jaeger/venv}/bin/python"
DEVTOOLS_DIR="${JAEGER_DEVTOOLS_DIR:-${REPO_ROOT}/../jaeger-devtools}"
RAW_TARGET="${1:-all}"
TARGET="${RAW_TARGET#--}"

run_evals() {
  echo "=== [EVALS & FITNESS] Behavioral Consistency (60 cases) + Architecture Fitness + Stage 0 Gates + Layering + Hygiene ==="
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/check_health.py"
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/gen_gateway_contracts.py" --check
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/gen_gateway_contracts.py" --check --out "${REPO_ROOT}/frontend/web/apps/desktop/src/lib/jaeger-gateway-contract.generated.ts"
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
  if [[ -x "${JAEGER_VENV:-${HOME}/.jaeger/venv}/bin/ruff" ]]; then
    "${JAEGER_VENV:-${HOME}/.jaeger/venv}/bin/ruff" check --no-cache --select E9,F63,F7,F82 "${REPO_ROOT}"
  fi
}

run_backend() {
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
    dev/tests
  run_voice_contracts
}

run_voice_contracts() {
  local voice_src="${REPO_ROOT}/packages/jaeger-kokoro-tts:${REPO_ROOT}/packages/jaeger-whisper-stt"
  PYTHONPATH="${voice_src}:${PYTHONPATH}" "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib \
    packages/jaeger-kokoro-tts/jaeger_kokoro_tts/tests/test_module_contract.py \
    packages/jaeger-whisper-stt/jaeger_whisper_stt/tests/test_module_contract.py
}

run_devtools() {
  echo "=== [DEVTOOLS] External jaeger-devtools Contract & Production QA Gates ==="
  if [[ ! -d "${DEVTOOLS_DIR}/scripts" ]]; then
    echo "[verify] External jaeger-devtools not found at ${DEVTOOLS_DIR}; skipping external torture suite."
    return 0
  fi
  if [[ -f "${DEVTOOLS_DIR}/scripts/verify_event_contract.py" ]]; then
    "${VENV_PY}" -B "${DEVTOOLS_DIR}/scripts/verify_event_contract.py"
  fi
  if [[ -x "${DEVTOOLS_DIR}/scripts/hard_prod_test.sh" && "${JAEGER_VERIFY_SKIP_TORTURE:-0}" != "1" ]]; then
    bash "${DEVTOOLS_DIR}/scripts/hard_prod_test.sh"
  fi
}

case "${TARGET}" in
  evals)    run_evals ;;
  backend)  run_backend ;;
  voice)    run_voice_contracts ;;
  frontend)
    (cd "${REPO_ROOT}/frontend/web"; bun run typecheck && bun run test)
    "${VENV_PY}" -B "${REPO_ROOT}/scripts/build-webui.py"
    ;;
  devtools) run_devtools ;;
  all)
    run_evals
    run_backend
    ;;
  full)
    run_evals
    run_backend
    run_devtools
    ;;
  *)        echo "Usage: $0 [all|evals|backend|voice|frontend|devtools|full|--evals|--full]"; exit 2 ;;
esac
