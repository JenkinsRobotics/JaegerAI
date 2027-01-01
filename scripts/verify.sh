#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPYCACHEPREFIX="${HOME}/.cache/jaeger/pycache"
export RUFF_CACHE_DIR="${TMPDIR:-/tmp}/jaeger-ruff-cache"

VENV_DIR="${JAEGER_VENV:-${HOME}/.jaeger/venv}"
[[ "$VENV_DIR" == /* ]] || VENV_DIR="$PWD/$VENV_DIR"
VENV_PY="$VENV_DIR/bin/python"
DEVTOOLS_DIR="${JAEGER_DEVTOOLS_DIR:-${REPO_ROOT}/../jaeger-devtools}"
[[ "$DEVTOOLS_DIR" == /* ]] || DEVTOOLS_DIR="$PWD/$DEVTOOLS_DIR"
RAW_TARGET="${1:-all}"
TARGET="${RAW_TARGET#--}"

case "$TARGET" in
  all|backend|evals|full|devtools|ci)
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
  evals|voice)           check_developer_packages pytest ;;
  all|backend|ci)        check_developer_packages pytest pytest-asyncio ;;
  full|devtools)         check_developer_packages pytest pytest-asyncio ;;
esac

DISCOVER_PY="${REPO_ROOT}/scripts/discover_packages.py"
STANDALONE_SRC_PATHS=""

ensure_pythonpath() {
  if [[ -n "$STANDALONE_SRC_PATHS" ]]; then
    return 0
  fi
  if [[ -f "$DISCOVER_PY" ]]; then
    local py_bin="python3"
    if ! command -v "$py_bin" >/dev/null 2>&1; then
      py_bin="${VENV_PY}"
    fi
    STANDALONE_SRC_PATHS="$("${py_bin}" -B "${DISCOVER_PY}" --src-paths --abs 2>/dev/null || true)"
  fi
  if [[ -z "$STANDALONE_SRC_PATHS" ]]; then
    local d
    for d in "${REPO_ROOT}"/packages/jaeger-*/src; do
      [[ -d "$d" ]] && STANDALONE_SRC_PATHS="${STANDALONE_SRC_PATHS:+${STANDALONE_SRC_PATHS}:}${d}"
    done
  fi
  export PYTHONPATH="${STANDALONE_SRC_PATHS}:${REPO_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"
}

collect_pkg_test_paths() {
  PKG_TEST_PATHS=()
  if [[ -f "$DISCOVER_PY" ]]; then
    local py_bin="python3"
    if ! command -v "$py_bin" >/dev/null 2>&1; then
      py_bin="${VENV_PY}"
    fi
    while IFS= read -r line; do
      [[ -n "$line" ]] && PKG_TEST_PATHS+=("$line")
    done < <("${py_bin}" -B "${DISCOVER_PY}" --test-paths --no-extra 2>/dev/null || true)
  fi
  if [[ ${#PKG_TEST_PATHS[@]} -eq 0 ]]; then
    local d
    for d in "${REPO_ROOT}"/packages/jaeger-*/tests; do
      [[ -d "$d" ]] && PKG_TEST_PATHS+=("${d#"${REPO_ROOT}/"}")
    done
  fi
}

run_stage0() {
  ensure_pythonpath
  cd "$REPO_ROOT"
  echo "=== [STAGE 0] Ruff + Code Health + Gateway Contracts + Prompt Surface ==="
  if [[ -x "$VENV_DIR/bin/ruff" ]]; then
    "$VENV_DIR/bin/ruff" check --no-cache --select E9,F63,F7,F82 "${REPO_ROOT}"
  fi
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/check_health.py"
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/gen_gateway_contracts.py" --check
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/prompt_surface.py" check
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/check_licenses.py" --scan-env --requirements "${REPO_ROOT}/dev/requirements-verify.txt"
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/check_assets_licenses.py"
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/check_repo_hygiene.py" --tracked-only
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/prepare_release.py" --check
  echo "=== [STAGE 0] Agent behavior benchmark ratchet ==="
  PYTHONPATH="${STANDALONE_SRC_PATHS}:${REPO_ROOT}" "${VENV_PY}" -B -m dev.benchmark.agent_behavior \
    --gate --baseline "${REPO_ROOT}/dev/benchmark/agent_behavior/baseline-56909e02a-dispatcher.json"
}

run_evals() {
  ensure_pythonpath
  cd "$REPO_ROOT"
  echo "=== [EVALS & FITNESS] Behavioral Consistency (60 cases) + Architecture Fitness + Stage 0 Gates + Layering + Hygiene ==="
  run_stage0
  "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib \
    packages/jaeger-evals/tests \
    packages/jaeger-gateway/tests/test_contract_codegen.py \
    dev/tests/test_code_health_ratchet.py \
    dev/tests/test_prompt_surface.py \
    dev/tests/test_architecture_fitness.py \
    dev/tests/test_package_layering.py \
    dev/tests/test_personal_data_hygiene.py \
    dev/tests/test_ci_hygiene.py
}

run_backend() {
  ensure_pythonpath
  collect_pkg_test_paths
  cd "$REPO_ROOT"
  echo "=== [BACKEND] All Discovered Standalone Python Packages + E2E + Layering + Hygiene ==="
  local extra_dirs=(dev/tests dev/benchmark)
  [[ -d "$REPO_ROOT/tests" ]] && extra_dirs+=(tests)
  [[ -d "$REPO_ROOT/extensions" ]] && extra_dirs+=(extensions)
  [[ -d "$REPO_ROOT/scripts/tests" ]] && extra_dirs+=(scripts/tests)
  "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib "${PKG_TEST_PATHS[@]}" "${extra_dirs[@]}"
  run_voice_contracts
}

run_voice_contracts() {
  ensure_pythonpath
  cd "$REPO_ROOT"
  local voice_src="${REPO_ROOT}/packages/jaeger-kokoro-tts:${REPO_ROOT}/packages/jaeger-whisper-stt"
  PYTHONPATH="${voice_src}:${PYTHONPATH}" "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib \
    -W error::pytest.PytestUnhandledThreadExceptionWarning -m "not model and not slow" \
    packages/jaeger-kokoro-tts/jaeger_kokoro_tts/tests \
    packages/jaeger-whisper-stt/jaeger_whisper_stt/tests
}

run_ci() {
  ensure_pythonpath
  collect_pkg_test_paths
  cd "$REPO_ROOT"
  local orig_home="${HOME}"
  local pw_cache="${PLAYWRIGHT_BROWSERS_PATH:-}"
  if [[ -z "$pw_cache" ]]; then
    if [[ -d "${orig_home}/Library/Caches/ms-playwright" ]]; then
      pw_cache="${orig_home}/Library/Caches/ms-playwright"
    elif [[ -d "${orig_home}/.cache/ms-playwright" ]]; then
      pw_cache="${orig_home}/.cache/ms-playwright"
    fi
  fi
  # Full-profile CI must not inherit the running Gateway's credentials or profile.
  local OLLAMA_API_KEY='' JAEGER_WORKBENCH_ONLY=0 JAEGER_DISABLE_EMBODIMENT=0
  export OLLAMA_API_KEY JAEGER_WORKBENCH_ONLY JAEGER_DISABLE_EMBODIMENT
  local ci_tmp
  ci_tmp="$(mktemp -d "${TMPDIR:-/tmp}/jaeger-verify-ci.XXXXXX")"
  trap 'rm -rf "${ci_tmp}"' RETURN
  mkdir -p "${ci_tmp}/home" "${ci_tmp}/state" "${ci_tmp}/pycache" "${ci_tmp}/ruff" "${ci_tmp}/web" "${ci_tmp}/core-dist"

  echo "=== [CI PREFLIGHT 1/5] Stage-0 Gates ==="
  RUFF_CACHE_DIR="${ci_tmp}/ruff" run_stage0
  PYTHONPATH="${STANDALONE_SRC_PATHS}:${REPO_ROOT}" "${VENV_PY}" -B "${REPO_ROOT}/scripts/refresh_api_registry.py" --check

  echo "=== [CI PREFLIGHT 2/5] Monolithic Full-Package Pytest (Isolated HOME & JAEGER_STATE_DIR) ==="
  local extra_dirs=(dev/tests dev/benchmark)
  [[ -d "$REPO_ROOT/tests" ]] && extra_dirs+=(tests)
  [[ -d "$REPO_ROOT/extensions" ]] && extra_dirs+=(extensions)
  [[ -d "$REPO_ROOT/scripts/tests" ]] && extra_dirs+=(scripts/tests)
  local pw_env=()
  [[ -n "$pw_cache" ]] && pw_env=("PLAYWRIGHT_BROWSERS_PATH=${pw_cache}")
  local xdist_args=()
  local workers="${JAEGER_VERIFY_WORKERS:-auto}"
  if [[ "$workers" != "0" ]] && "${VENV_PY}" -B -c "import xdist" >/dev/null 2>&1; then
    xdist_args=(-n "$workers" --dist worksteal)
  fi
  env \
    HOME="${ci_tmp}/home" \
    JAEGER_STATE_DIR="${ci_tmp}/state" \
    JAEGER_NO_ATTACH=1 \
    JAEGER_TEST_HEADLESS=1 \
    PYTHONHASHSEED=0 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPYCACHEPREFIX="${ci_tmp}/pycache" \
    RUFF_CACHE_DIR="${ci_tmp}/ruff" \
    PYTHONPATH="${STANDALONE_SRC_PATHS}:${REPO_ROOT}" \
    ${pw_env[@]+"${pw_env[@]}"} \
    "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib -W error::pytest.PytestUnhandledThreadExceptionWarning ${xdist_args[@]+"${xdist_args[@]}"} "${PKG_TEST_PATHS[@]}" "${extra_dirs[@]}"

  env \
    HOME="${ci_tmp}/home" \
    JAEGER_STATE_DIR="${ci_tmp}/state" \
    JAEGER_NO_ATTACH=1 \
    JAEGER_TEST_HEADLESS=1 \
    PYTHONHASHSEED=0 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPYCACHEPREFIX="${ci_tmp}/pycache" \
    PYTHONPATH="${REPO_ROOT}/packages/jaeger-kokoro-tts:${REPO_ROOT}/packages/jaeger-whisper-stt:${STANDALONE_SRC_PATHS}:${REPO_ROOT}" \
    "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib \
      -W error::pytest.PytestUnhandledThreadExceptionWarning -m "not model and not slow" \
      packages/jaeger-kokoro-tts/jaeger_kokoro_tts/tests \
      packages/jaeger-whisper-stt/jaeger_whisper_stt/tests

  echo "=== [CI] jaeger-browser worker and jaeger-design-tokens ==="
  if ! command -v node >/dev/null 2>&1; then
    echo "[verify ci] node is required for browser and design-tokens tests" >&2
    return 1
  fi
  env HOME="${ci_tmp}/home" node --test packages/jaeger-browser/tests/*.test.mjs
  env HOME="${ci_tmp}/home" npm test --prefix packages/jaeger-design-tokens

  echo "=== [CI PREFLIGHT 3/5] Portable Core Clean-Venv Wheel Smoke Test ==="
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/build-core.py" --output "${ci_tmp}/core-dist"
  "${VENV_PY}" -B "${REPO_ROOT}/dev/tests/check_portable_core.py" "${ci_tmp}/core-dist"

  echo "=== [CI PREFLIGHT 4/5] Nexus WebUI Clean Build & Test ==="
  JAEGER_UI_CACHE="${ci_tmp}/web" "${VENV_PY}" -B "${REPO_ROOT}/scripts/build-webui.py" --verify --cache-only
  if "${VENV_PY}" -B -c "import playwright" >/dev/null 2>&1; then
    env ${pw_env[@]+"${pw_env[@]}"} "${VENV_PY}" -B "${REPO_ROOT}/frontend/nexus/scripts/check-duo-containment.py" --dist "${ci_tmp}/web/$(cat "${ci_tmp}/web/current")/dist"
  fi

  echo "=== [CI PREFLIGHT 5/5] Shell Syntax & Zero-Runtime-Junk Check ==="
  for script in install.sh jaeger scripts/*.sh .githooks/pre-push; do
    [[ -f "$script" ]] && bash -n "$script"
  done
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/check_repo_hygiene.py"
  local junk
  junk="$(git status --porcelain --ignored | grep -E '__pycache__|\.pytest_cache|\.ruff_cache|\.jaeger_ai|\.jaeger_agent' || true)"
  if [[ -n "$junk" ]]; then
    echo "[verify ci] Forbidden in-repo runtime junk detected:" >&2
    echo "$junk" >&2
    return 1
  fi
  echo "=== [CI PREFLIGHT] ALL 5 GATES PASSED ==="
}

uses_retired_frontend() {
  local script="$1" referenced
  # The old Playwright swarm builds routes by appending paths to a bare origin.
  # frontend/web (the Hermes-derived workbench) left the 0.0.8 release; Nexus is the only UI.
  local retired='jaeger_ai/interfaces/(studio|nexus)([^[:alnum:]_]|$)|frontend/web([^[:alnum:]_]|$)|https?://(127\.0\.0\.1|localhost|\[::1\]):879[89]([^[:digit:]]|$)'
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
      echo "[verify] Skipping $script targeting the retired Studio/Nexus or frontend/web UI. Used the in-repo Nexus build. External QA remains unverified."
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
  ensure_pythonpath
  # Nexus is the only web UI: the gate is its clean npm ci + test + production build
  # (scripts/build-webui.py --verify), then the canonical Gateway event contract.
  echo "=== [DEVTOOLS] Nexus WebUI build (tests included) and canonical Gateway event contract ==="
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/gen_gateway_contracts.py" --check
  (cd "${REPO_ROOT}"; "${VENV_PY}" -B -m pytest -q --no-header -p no:cacheprovider --import-mode=importlib \
    packages/jaeger-gateway/tests/test_canonical_ws.py packages/jaeger-gateway/tests/test_event_audience.py)
  "${VENV_PY}" -B "${REPO_ROOT}/scripts/build-webui.py" --verify
  run_external_devtools compatible
}

run_live() {
  ensure_pythonpath
  cd "$REPO_ROOT"
  PYTHONPATH="${STANDALONE_SRC_PATHS}:${REPO_ROOT}" "${VENV_PY}" -B "${REPO_ROOT}/scripts/verify_live.py" ${@+"$@"}
}

case "${TARGET}" in
  evals)    run_evals ;;
  backend)  run_backend ;;
  voice)    run_voice_contracts ;;
  ci)       run_ci ;;
  live)
    shift || true
    run_live ${@+"$@"}
    ;;
  frontend)
    "${VENV_PY}" -B "${REPO_ROOT}/scripts/build-webui.py" --verify
    ;;
  devtools) run_devtools ;;
  external-devtools) run_external_devtools explicit ;;
  all)
    run_evals
    run_backend
    ;;
  full)
    run_evals
    run_backend
    run_devtools
    ;;
  *)        echo "Usage: $0 [all|ci|live|evals|backend|voice|frontend|devtools|external-devtools|full|--evals|--full]"; exit 2 ;;
esac
