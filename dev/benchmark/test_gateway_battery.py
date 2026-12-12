from __future__ import annotations

from pathlib import Path

from dev.benchmark.gateway_battery import TASKS, Task, grade, prepare


def test_codex_replacement_suite_has_broad_unique_coverage() -> None:
    assert len(TASKS) >= 25
    assert len({task.id for task in TASKS}) == len(TASKS)
    assert len({task.category for task in TASKS}) >= 20
    assert all(task.max_tool_calls > 0 and task.max_seconds > 0 for task in TASKS)
    assert all(set(task.unchanged) <= set(task.seed) for task in TASKS)


def test_prepare_creates_nested_fixtures(tmp_path: Path, monkeypatch) -> None:
    import dev.benchmark.gateway_battery as battery

    monkeypatch.setattr(battery, "BENCH_ROOT", tmp_path)
    task = Task("nested", "inspect", {"src/pkg/file.py": "VALUE=1\n"}, "true")
    workspace = prepare("test/model", task)
    assert (workspace / "src/pkg/file.py").read_text(encoding="utf-8") == "VALUE=1\n"


def test_grade_separates_scope_response_and_efficiency(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("original\n", encoding="utf-8")
    task = Task(
        "dimensions", "inspect", {"keep.txt": "original\n"}, "true",
        unchanged=("keep.txt",), answer_contains_all=("verified",), max_tool_calls=1, max_seconds=2,
    )
    dimensions, _ = grade(task, tmp_path, answer="Verified", tools=["read_file"], elapsed_s=1)
    assert dimensions == {"artifact": True, "scope": True, "response": True, "efficiency": True}
    dimensions, _ = grade(task, tmp_path, answer="unknown", tools=["read_file", "shell"], elapsed_s=3)
    assert dimensions == {"artifact": True, "scope": True, "response": False, "efficiency": False}


def test_changed_protected_input_stops_verification(tmp_path: Path, monkeypatch) -> None:
    import dev.benchmark.gateway_battery as battery

    def unexpected_verifier(*args):
        raise AssertionError("Never execute project code after a protected input changed")

    monkeypatch.setattr(battery, "_verify", unexpected_verifier)
    task = Task("protected", "inspect", {"keep.txt": "original\n"}, "true", unchanged=("keep.txt",))
    (tmp_path / "keep.txt").write_text("changed\n", encoding="utf-8")
    dimensions, reason = grade(task, tmp_path, answer="Verified", tools=["read_file"], elapsed_s=1)
    assert dimensions == {"artifact": False, "scope": False, "response": False, "efficiency": False}
    assert "before verification" in reason
