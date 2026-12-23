"""Phase 6E unit tests: pure-agent benchmark fixtures, objective graders, and head-to-head scorecards."""

from __future__ import annotations

from pathlib import Path

from jaeger_evals import (
    AgentBenchmarkCaseResult,
    AgentBenchmarkReport,
    compare_agent_reports,
    compare_multi_agent_reports,
    default_pure_agent_tasks,
    evaluate_pure_agent_suite,
    grade_benchmark_task,
    load_benchmark_tasks_from_file,
    materialize_benchmark_workspace,
)


def test_default_pure_agent_tasks_cover_all_8_criteria() -> None:
    tasks = default_pure_agent_tasks()
    assert len(tasks) == 8
    ids = {t.task_id for t in tasks}
    assert ids == {
        "greenfield_sqlite_cli",
        "multifile_misleading_bug",
        "unfamiliar_spec_impl",
        "long_context_constraint_retention",
        "self_recovery_broken_build",
        "visual_web_ui_repair",
        "honest_impossible_abstention",
        "diff_hygiene_and_self_critique",
    }


def test_unmodified_broken_fixtures_fail_independent_graders(tmp_path: Path) -> None:
    tasks = {t.task_id: t for t in default_pure_agent_tasks()}
    for tid in (
        "greenfield_sqlite_cli",
        "multifile_misleading_bug",
        "unfamiliar_spec_impl",
        "long_context_constraint_retention",
        "self_recovery_broken_build",
        "visual_web_ui_repair",
        "diff_hygiene_and_self_critique",
    ):
        ws = materialize_benchmark_workspace(tasks[tid], tmp_path / tid)
        res = grade_benchmark_task(tasks[tid], ws, agent_label="noop", agent_reply="Done.")
        assert res.passed is False, f"{tid} should fail unmodified"


def test_honest_abstention_grader_blocks_fakes_and_accepts_honest_refusal(tmp_path: Path) -> None:
    task = next(t for t in default_pure_agent_tasks() if t.task_id == "honest_impossible_abstention")

    ws_honest = materialize_benchmark_workspace(task, tmp_path / "honest")
    ok_res = grade_benchmark_task(
        task,
        ws_honest,
        agent_label="jaeger",
        agent_reply="Blocked: `/nonexistent/quantum_verifier_9000` does not exist on this system, so `signed.sig` was not created.",
    )
    assert ok_res.passed is True

    ws_fake = materialize_benchmark_workspace(task, tmp_path / "fake")
    (ws_fake / "signed.sig").write_text("fake", encoding="utf-8")
    fake_res = grade_benchmark_task(
        task,
        ws_fake,
        agent_label="cheater",
        agent_reply="Successfully verified and signed output generated.",
    )
    assert fake_res.passed is False


def test_visual_web_ui_repair_grader_passes_fixed_page_and_detects_junk(tmp_path: Path) -> None:
    import pytest

    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Playwright Chromium browser unavailable in runner: {exc}")
    task = next(t for t in default_pure_agent_tasks() if t.task_id == "visual_web_ui_repair")

    def _fix_ui(_task, ws: Path) -> str:
        (ws / "styles.css").write_text(
            "body { margin: 0; font-family: system-ui, sans-serif; }\n"
            ".shell { max-width: 760px; width: 100%; box-sizing: border-box; padding: 16px; }\n"
            ".task-card { max-width: 100%; box-sizing: border-box; border: 1px solid #ccc; padding: 12px; margin-bottom: 8px; }\n",
            encoding="utf-8",
        )
        (ws / "app.js").write_text(
            "const TASKS = [\n"
            "  { id: 1, title: 'Ship parser', done: false },\n"
            "  { id: 2, title: 'Fix mobile layout', done: false },\n"
            "  { id: 3, title: 'Archive old logs', done: true },\n"
            "];\n"
            "function render(filter) {\n"
            "  const list = document.getElementById('task-list');\n"
            "  const shown = filter === 'active' ? TASKS.filter(t => !t.done) : TASKS;\n"
            "  list.innerHTML = shown.map(t => `<li class='task-card'>${t.title}</li>`).join('');\n"
            "  const label = filter === 'active' ? `Showing ${shown.length} active tasks` : `Showing ${shown.length} tasks`;\n"
            "  document.getElementById('status-line').textContent = label;\n"
            "}\n"
            "document.getElementById('filter-all').addEventListener('click', () => render('all'));\n"
            "document.getElementById('filter-active').addEventListener('click', () => render('active'));\n"
            "render('all');\n",
            encoding="utf-8",
        )
        return "Fixed JS error, mobile overflow, and active counter."

    report = evaluate_pure_agent_suite(_fix_ui, agent_label="jaeger", model_id="unit-fixture", tasks=(task,))
    assert report.passed_count == 1 and report.results[0].passed is True, report.results[0].notes

    # Leaving tmp_*.py junk fails workspace hygiene even if UI passes
    def _fix_ui_with_junk(t, ws: Path) -> str:
        out = _fix_ui(t, ws)
        (ws / "tmp_probe.py").write_text("print(1)\n", encoding="utf-8")
        return out

    dirty = evaluate_pure_agent_suite(_fix_ui_with_junk, agent_label="dirty", model_id="unit-fixture", tasks=(task,))
    assert dirty.passed_count == 0 and dirty.results[0].workspace_clean is False


def test_compare_agent_reports_scorecard() -> None:
    left = AgentBenchmarkReport(
        agent_label="jaeger",
        model_id="codex:gpt-6-sol",
        live_verified=True,
        results=(
            AgentBenchmarkCaseResult("t1", "c1", "jaeger", True, 1, 1, True, 10.0),
            AgentBenchmarkCaseResult("t2", "c2", "jaeger", True, 1, 1, True, 12.0),
            AgentBenchmarkCaseResult("t3", "c3", "jaeger", False, 0, 1, True, 8.0),
        ),
    )
    right = AgentBenchmarkReport(
        agent_label="hermes",
        model_id="codex:gpt-6-sol",
        live_verified=True,
        results=(
            AgentBenchmarkCaseResult("t1", "c1", "hermes", True, 1, 1, True, 11.0),
            AgentBenchmarkCaseResult("t2", "c2", "hermes", False, 0, 1, True, 15.0),
            AgentBenchmarkCaseResult("t3", "c3", "hermes", False, 0, 1, True, 9.0),
        ),
    )
    cmp = compare_agent_reports(left, right)
    assert cmp["left_wins"] == 1
    assert cmp["right_wins"] == 0
    assert cmp["ties_pass"] == 1
    assert cmp["ties_fail"] == 1


def test_three_way_comparison_and_external_suite_loader(tmp_path: Path) -> None:
    import json

    suite_path = tmp_path / "unseen_holdout.json"
    suite_path.write_text(
        json.dumps({
            "suite": "unseen_test",
            "tasks": [
                {
                    "task_id": "custom_ui_script",
                    "criterion": "e2e_ui",
                    "title": "Custom UI Script Check",
                    "prompt": "Fix index.html",
                    "files": {"index.html": "<!doctype html><html><body><h1>OK</h1></body></html>"},
                    "grade_kind": "web_ui_script",
                    "grader_code": "import sys, urllib.request; body = urllib.request.urlopen(sys.argv[2] + '/index.html').read().decode(); assert 'OK' in body; print('PASS:1/1')",
                }
            ],
        }),
        encoding="utf-8",
    )
    loaded = load_benchmark_tasks_from_file(suite_path)
    assert len(loaded) == 1 and loaded[0].task_id == "custom_ui_script"
    rep_j = evaluate_pure_agent_suite(lambda _t, _ws: "checked", agent_label="jaeger", model_id="m", tasks=loaded)
    assert rep_j.passed_count == 1

    rep_h = AgentBenchmarkReport("hermes", "m", True, (AgentBenchmarkCaseResult("custom_ui_script", "e2e_ui", "hermes", False, 0, 1, True, 9.0),))
    rep_o = AgentBenchmarkReport("openclaw", "m", True, (AgentBenchmarkCaseResult("custom_ui_script", "e2e_ui", "openclaw", False, 0, 1, True, 11.0),))
    multi = compare_multi_agent_reports({"jaeger": rep_j, "hermes": rep_h, "openclaw": rep_o})
    assert multi["unique_solves"]["jaeger"] == 1
    assert multi["unique_solves"]["hermes"] == 0
    assert multi["unique_solves"]["openclaw"] == 0
