"""Unit and regression-proof tests for scripts/check_health.py blocking ratchet."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("jaeger_check_health", REPO_ROOT / "scripts" / "check_health.py")
assert _SPEC is not None and _SPEC.loader is not None
check_health = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = check_health
_SPEC.loader.exec_module(check_health)


def _rules(source: str) -> list[str]:
    return [f.rule for f in check_health.analyze_source(source, "sample.py")]


def test_catches_silent_except_jh001() -> None:
    assert "JH001" in _rules("try:\n    work()\nexcept ValueError:\n    pass\n")
    assert "JH001" in _rules("def f():\n    try:\n        return work()\n    except ValueError:\n        return None\n")
    # Logging or returning a meaningful object is allowed for specific exceptions
    assert "JH001" not in _rules("try:\n    work()\nexcept ValueError as err:\n    log(err)\n")


def test_catches_bare_except_jh002() -> None:
    rules = _rules("try:\n    work()\nexcept:\n    log('oops')\n")
    assert "JH002" in rules


def test_catches_blind_except_exception_without_traceback_jh003() -> None:
    assert "JH003" in _rules("try:\n    work()\nexcept Exception as e:\n    logger.warning('fail %s', e)\n")
    assert "JH003" not in _rules("try:\n    work()\nexcept Exception:\n    logger.exception('fail')\n")
    assert "JH003" not in _rules("try:\n    work()\nexcept Exception:\n    logger.error('fail', exc_info=True)\n")
    assert "JH003" not in _rules("try:\n    work()\nexcept Exception:\n    cleanup()\n    raise\n")


def test_catches_untimed_subprocess_and_http_jh004() -> None:
    assert "JH004" in _rules("import subprocess\nsubprocess.run(['echo', 'hi'])\n")
    assert "JH004" not in _rules("import subprocess\nsubprocess.run(['echo', 'hi'], timeout=5)\n")
    assert "JH004" in _rules("import requests\nrequests.get('https://example.com')\n")
    assert "JH004" not in _rules("import requests\nrequests.get('https://example.com', timeout=10)\n")


def test_catches_blocking_calls_in_async_def_jh005() -> None:
    assert "JH005" in _rules("import time\nasync def run():\n    time.sleep(1)\n")
    assert "JH005" in _rules("async def run(p):\n    return p.read_text()\n")
    assert "JH005" in _rules("async def run():\n    with open('x.txt') as f:\n        return f.read()\n")
    # Sync helper nested inside async def is NOT flagged (typically handed to asyncio.to_thread)
    assert "JH005" not in _rules("async def run(p):\n    def _sync():\n        return p.read_text()\n    return _sync\n")


def test_catches_dangling_create_task_jh006() -> None:
    assert "JH006" in _rules("import asyncio\nasync def run():\n    asyncio.create_task(bg())\n")
    assert "JH006" not in _rules("import asyncio\nasync def run(tasks):\n    t = asyncio.create_task(bg())\n    tasks.add(t)\n")


def test_catches_oversized_function_and_nesting_and_file_jh007_jh008_jh009() -> None:
    long_fn = "def huge():\n" + "    x = 1\n" * (check_health.MAX_FUNC_LINES + 5)
    assert "JH007" in _rules(long_fn)

    deep = (
        "def deep(a):\n"
        "    if a:\n"
        "        for x in a:\n"
        "            if x:\n"
        "                with ctx():\n"
        "                    try:\n"
        "                        if x > 1:\n"
        "                            while x > 2:\n"
        "                                break\n"
        "                    except ValueError:\n"
        "                        log()\n"
    )
    assert "JH008" in _rules(deep)

    long_file = "x = 1\n" * (check_health.MAX_FILE_LINES + 5)
    assert "JH009" in _rules(long_file)


def test_explicit_waiver_works_and_ratchet_blocks_new_regressions() -> None:
    waived = "try:\n    work()\nexcept ValueError:  # health: allow JH001 -- intentional probe\n    pass\n"
    assert _rules(waived) == []

    baseline = {"existing.py": {"JH001": 1}}
    findings = [
        check_health.Finding("existing.py", 10, "JH001", "old"),
        check_health.Finding("existing.py", 20, "JH001", "new regression"),
        check_health.Finding("brand_new.py", 5, "JH004", "untimed subprocess"),
    ]
    counts = {"existing.py": {"JH001": 2}, "brand_new.py": {"JH004": 1}}
    regressions = check_health.compare_against_baseline(findings, counts, baseline)
    assert [(r.path, r.line, r.rule) for r in regressions] == [
        ("brand_new.py", 5, "JH004"),
        ("existing.py", 20, "JH001"),
    ]


def test_repo_code_health_baseline_is_green() -> None:
    assert check_health.main([]) == 0
