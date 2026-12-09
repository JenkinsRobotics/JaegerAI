#!/usr/bin/env bash
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
audit=$(mktemp -d "${TMPDIR:-/tmp}/jaeger-studio-audit.XXXXXX")
export AGENT_PYTHON="${AGENT_PYTHON:-$HOME/.jaeger/venvs/studio-agent-1.6.1/bin/python}"
export JAEGER_STUDIO_CACHE="$audit/build"
export STUDIO_TEST_RESULTS="$audit/results"
export PLAYWRIGHT_JSON_OUTPUT_FILE="$audit/test-results.json"
export PYTHONDONTWRITEBYTECODE=1

if [[ ! -x "$AGENT_PYTHON" ]]; then
  printf 'Set AGENT_PYTHON to the Python used by Studio (expected %s).\n' "$AGENT_PYTHON" >&2
  exit 1
fi

printf 'Studio UI audit reports: %s\n' "$audit"
cd "$repo"
"$AGENT_PYTHON" -B -c 'from jaeger_ai.interfaces.studio.build import build; build()'
cd jaeger_ai/interfaces/studio/web
system_chrome='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
if [[ -z "${PLAYWRIGHT_CHROMIUM_EXECUTABLE:-}" && -x "$system_chrome" ]]; then
  bundled_chromium=$(node -p 'require("@playwright/test").chromium.executablePath()')
  if [[ ! -x "$bundled_chromium" ]]; then
    export PLAYWRIGHT_CHROMIUM_EXECUTABLE="$system_chrome"
  fi
fi
test_status=0
npm exec -- playwright test --config=playwright.product.config.ts --reporter=line,json "$@" || test_status=$?
if [[ -f "$PLAYWRIGHT_JSON_OUTPUT_FILE" ]]; then
  "$AGENT_PYTHON" -B "$repo/scripts/summarize-studio-controls.py" "$PLAYWRIGHT_JSON_OUTPUT_FILE" "$audit/control-evidence.json"
fi
exit "$test_status"
