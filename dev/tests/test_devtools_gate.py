"""Verify gate selection without invoking a user's external tools or local services."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

VERIFY = Path(__file__).resolve().parents[2] / "scripts/verify.sh"


@pytest.fixture
def checks(tmp_path):
    scripts = tmp_path / "external/scripts"
    scripts.mkdir(parents=True)
    python = tmp_path / "env/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text(
        '#!/bin/sh\necho "$PWD $@"\ncase "$*" in\n'
        '  *check_workbench_events.py*) exit "${PROBE_STATUS:-0}";;\n'
        '  *check_workbench_chat.py*) exit "${BROWSER_STATUS:-0}";;\nesac\n'
    )
    python.chmod(0o700)

    def invoke(target="devtools", *, script=VERIFY, **extra):
        return subprocess.run(
            ["bash", str(script), target],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            cwd=tmp_path,
            env={
                **os.environ,
                "JAEGER_DEVTOOLS_DIR": str(scripts.parent),
                "JAEGER_VENV": str(tmp_path / "env"),
                "JAEGER_VERIFY_SKIP_TORTURE": "0",
                "JAEGER_VERIFY_UI_CACHE": "",
                "JAEGER_VERIFY_INSTALL_VENV": "",
                **extra,
            },
        )

    return scripts, invoke


def test_local_event_proof_is_required_without_external_tools(checks):
    _, invoke = checks
    result = invoke()
    assert result.returncode == 0, result.stderr
    for expected in (
        "gen_gateway_contracts.py --check",
        "test_canonical_ws.py",
        "check_workbench_events.py",
    ):
        assert expected in result.stdout
    assert invoke(PROBE_STATUS="17").returncode == 17
    assert invoke("external-devtools").returncode != 0
    assert "check_workbench_chat.py" not in result.stdout
    assert "JAEGER_VERIFY_UI_CACHE" in result.stdout and "not run" in result.stdout


@pytest.mark.parametrize("target", ["devtools", "full"])
def test_current_ui_gate_is_enforced_with_an_explicit_install(checks, tmp_path, target):
    scripts, invoke = checks
    (scripts / "hard_prod_test.sh").write_text("echo current-load-test\n")
    cache = tmp_path / "installed cache"
    runtime = tmp_path / "installed runtime"
    config = {
        "JAEGER_VERIFY_UI_CACHE": str(cache),
        "JAEGER_VERIFY_INSTALL_VENV": str(runtime),
    }
    result = invoke(target, **config)
    assert result.returncode == 0, result.stderr
    assert "check_workbench_events.py" in result.stdout
    assert result.stdout.count("check_workbench_chat.py") == 1
    assert f"--venv {runtime} --cache {cache}" in result.stdout
    assert "current-load-test" in result.stdout
    assert invoke(target, **config, BROWSER_STATUS="45").returncode == 45


def test_only_retired_external_checks_are_skipped_and_can_be_explicitly_requested(
    checks,
):
    scripts, invoke = checks
    checker = scripts / "verify_event_contract.py"
    checker.write_text("target = 'jaeger_ai/interfaces/studio/web/src/App.tsx'\n")
    suite = scripts / "hard_prod_test.sh"
    suite.write_text(
        "#!/bin/sh\n# calls verify_event_contract.py\necho hard-suite-ran\n"
    )
    suite.chmod(0o700)
    current = invoke()
    assert current.returncode == 0
    assert "retired" in current.stdout and "check_workbench_events.py" in current.stdout
    assert str(checker) not in current.stdout and "hard-suite-ran" not in current.stdout
    assert "hard-suite-ran" in invoke("external-devtools").stdout
    suite.write_text("#!/bin/sh\necho compatible-load-suite\n")
    assert "compatible-load-suite" in invoke().stdout
    checker.write_text("target = 'frontend/web/apps/desktop'\n")
    result = invoke()
    assert str(checker) in result.stdout and "compatible-load-suite" in result.stdout
    (scripts / "tab_a11y_audit.mjs").write_text(
        "const root = 'http://127.0.0.1:8798/#chat'"
    )
    suite.write_text(
        "#!/bin/sh\n# calls tab_a11y_audit.mjs\necho old-accessibility-test\n"
    )
    result = invoke()
    assert (
        str(checker) in result.stdout and "old-accessibility-test" not in result.stdout
    )


def test_workbench_ui_needs_an_explicit_cache(checks, tmp_path):
    _, invoke = checks
    assert invoke("workbench-ui", JAEGER_VERIFY_UI_CACHE="").returncode != 0
    result = invoke("workbench-ui", JAEGER_VERIFY_UI_CACHE=str(tmp_path / "ui"))
    assert result.returncode == 0
    assert (
        "check_workbench_chat.py" in result.stdout
        and str(tmp_path / "ui") in result.stdout
    )


@pytest.mark.parametrize("target", ["voice", "backend", "evals"])
def test_verification_uses_checkout_paths_when_launched_elsewhere(checks, target):
    _, invoke = checks
    result = invoke(target)
    assert result.returncode == 0, result.stderr
    assert f"{VERIFY.parents[1]} -B -m pytest" in result.stdout


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8798", "http://localhost:8799", "http://[::1]:8798"])
def test_retired_origin_constants_are_skipped_even_without_a_trailing_slash(checks, origin):
    scripts, invoke = checks
    audit = scripts / "ui_ux_torture_swarm.mjs"
    audit.write_text(f"const BASE = '{origin}'")
    suite = scripts / "hard_prod_test.sh"
    suite.write_text("# calls ui_ux_torture_swarm.mjs\necho unexpected-legacy-target\n")
    result = invoke()
    assert result.returncode == 0 and "unexpected-legacy-target" not in result.stdout
    assert "retired" in result.stdout and "External QA remains unverified" in result.stdout
    audit.write_text("const BASE = 'http://localhost:33418'")
    suite.write_text("# calls ui_ux_torture_swarm.mjs\nexit 39\n")
    assert invoke().returncode == 39


def test_backend_and_ci_include_benchmark_self_tests(checks):
    _, invoke = checks
    result = invoke("backend")
    assert result.returncode == 0, result.stderr
    pytest_command = next(line for line in result.stdout.splitlines() if "dev/tests" in line)
    assert "dev/benchmark" in pytest_command.split()
    workflow = (VERIFY.parents[1] / ".github/workflows/ci.yml").read_text()
    commands = workflow.replace("\\\n", "").splitlines()
    assert any(
        "-m pytest" in line and {"dev/tests", "dev/benchmark"} <= set(line.split())
        for line in commands
    )


@pytest.mark.parametrize(
    ("target", "missing"),
    [
        ("all", ["pytest", "pytest-asyncio"]),
        ("--backend", ["pytest", "pytest-asyncio"]),
        ("evals", ["pytest"]),
        ("voice", ["pytest"]),
        ("full", ["pytest", "pytest-asyncio", "playwright"]),
        ("devtools", ["pytest", "pytest-asyncio", "playwright"]),
        ("workbench-ui", ["playwright"]),
    ],
)
def test_missing_developer_packages_stop_before_any_gates(checks, tmp_path, target, missing):
    _, invoke = checks
    python = tmp_path / "env/bin/python"
    python.write_text(
        '#!/bin/sh\nif [ "$2" = -c ]; then exec "$TEST_PYTHON" -S "$@"; fi\n'
        'echo "unexpected gate" >&2; exit 96\n'
    )
    result = invoke(
        target, TEST_PYTHON=sys.executable, PYTHONPATH="",
        JAEGER_VERIFY_UI_CACHE=str(tmp_path / "ui"),
    )
    assert result.returncode != 0 and "unexpected gate" not in result.stderr
    assert "README.md" in result.stderr and "Development" in result.stderr
    assert all(package in result.stderr for package in missing)
    if target == "workbench-ui":
        assert "pytest" not in result.stderr
    if target == "all":
        assert "playwright" not in result.stderr


@pytest.mark.parametrize("target", ["all", "backend", "evals", "devtools", "full", "workbench-ui"])
def test_source_archive_points_to_git_clone_before_checking_packages(checks, tmp_path, target):
    _, invoke = checks
    script = tmp_path / "archive/scripts/verify.sh"
    script.parent.mkdir(parents=True)
    shutil.copyfile(VERIFY, script)
    result = invoke(target, script=script, JAEGER_VERIFY_UI_CACHE=str(tmp_path / "ui"))
    assert result.returncode != 0 and not result.stdout
    assert "dev/" in result.stderr and "git clone" in result.stderr
