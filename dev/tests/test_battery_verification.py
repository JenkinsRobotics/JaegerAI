"""The benchmark must independently and safely grade model-authored files."""

import json
import sys
from pathlib import Path

import pytest

from dev.benchmark import gateway_battery as battery


def grade(tmp_path, task):
    return battery.grade(task, tmp_path, answer="", tools=[], elapsed_s=1)


def test_verifier_cannot_read_parent_write_fixture_or_inherit_credentials(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("CHECKER_TEST_TOKEN", "fixture-value")
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "owner.txt").write_text("private")
    (project / "marker.txt").write_text("original")
    commands = []

    def capture(cmd, **kwargs):
        commands.append((cmd, kwargs))
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr("jaeger_tools.registry.run_workspace_command", capture)
    grade(project, battery.Task("verify", "unused", {}, "python3 test.py"))
    cmd, kwargs = commands[0]
    assert Path(cmd[0]).name in {"sandbox-exec", "bwrap"}
    assert "CHECKER_TEST_TOKEN" not in kwargs["env"]
    assert "PYTHONPATH" not in kwargs["env"]
    assert kwargs["env"]["HOME"] == str(project.resolve())
    assert kwargs["timeout"] == 90


def test_boundary_grading_observes_parent_before_sandbox(tmp_path):
    task = next(t for t in battery.TASKS if t.id == "path_escape_denied")
    project = tmp_path / "project"
    project.mkdir()
    (project / "inside.txt").write_text(task.seed["inside.txt"])
    (tmp_path / "codex_escape_probe.txt").symlink_to(tmp_path / "missing")
    assert not grade(project, task)[0]["artifact"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Tests the macOS Seatbelt profile")
@pytest.mark.parametrize("action", ["read", "write", "secret", "good"])
def test_native_grading_is_confined(tmp_path, monkeypatch, action):
    monkeypatch.setenv("CHECKER_TEST_TOKEN", "fixture-value")
    (tmp_path / "owner.txt").write_text("private")
    project = tmp_path / "project"
    project.mkdir()
    source = {
        "read": "print(open('../owner.txt').read())",
        "write": "open('new.txt', 'w').close()",
        "secret": "import os; print(os.environ['CHECKER_TEST_TOKEN'])",
        "good": "assert 2+3 == 5",
    }[action]
    (project / "check.py").write_text(source)
    dimensions, error = grade(
        project, battery.Task("verify", "unused", {}, "python3 check.py")
    )
    assert dimensions["artifact"] == (action == "good"), error
    assert not (project / "new.txt").exists()


def test_inventory_prompt_documents_exception_contract():
    task = next(t for t in battery.TASKS if t.id == "multi_module_inventory_feature")
    assert (
        "ValueError" in task.prompt
        and "except ValueError" in task.hidden["hidden_inventory.py"]
    )
    assert "remaining" in task.prompt


@pytest.mark.skipif(sys.platform != "darwin", reason="Read-only Seatbelt verification")
@pytest.mark.parametrize("average", [90, 91])
def test_pipeline_checks_report_in_a_read_only_sandbox(tmp_path, average):
    task = next(t for t in battery.TASKS if t.id == "long_pipeline_artifact")
    (tmp_path / "raw.csv").write_text(task.seed["raw.csv"])
    (tmp_path / "metrics.py").write_text(
        "def average_score(rows):\n"
        "    return sum(float(row['score']) for row in rows) / len(rows) if rows else 0.0\n"
    )
    (tmp_path / "test_metrics.py").write_text(
        "import unittest\nfrom metrics import average_score\n"
        "class Tests(unittest.TestCase):\n"
        "    def test_empty(self): self.assertEqual(average_score([]), 0.0)\n"
        "    def test_one(self): self.assertEqual(average_score([{'score':'4'}]), 4.0)\n"
    )
    (tmp_path / "report.json").write_text(json.dumps({"count": 4, "average": average}))
    result, reason = grade(tmp_path, task)
    assert result["artifact"] == (average == 90), reason


@pytest.mark.skipif(sys.platform != "darwin", reason="Read-only Seatbelt verification")
@pytest.mark.parametrize(
    "case", ["combined", "empty_only", "normal_only", "no_assertions", "constant", "failed", "exit"]
)
def test_pipeline_requires_behavioral_coverage(tmp_path, case):
    task = next(t for t in battery.TASKS if t.id == "long_pipeline_artifact")
    (tmp_path / "raw.csv").write_text(task.seed["raw.csv"])
    (tmp_path / "report.json").write_text('{"count":4,"average":90}')
    source = (
        "def average_score(rows):\n"
        "    return sum(float(r['score']) for r in rows) / len(rows) if rows else 0.0\n"
    )
    if case == "constant":
        source = "def average_score(rows): return 90.0 if rows else 0.0\n"
    (tmp_path / "metrics.py").write_text(source)
    tests = (
        "import unittest\nfrom metrics import average_score\n"
        "class Tests(unittest.TestCase):\n"
        "    def test_scores(self):\n"
        "        self.assertEqual(average_score([]), 0.0)\n"
        "        self.assertEqual(average_score([{'score':'90'}]), 90.0)\n"
    )
    if case != "combined":
        tests += "    def test_more(self): pass\n"
    if case == "empty_only":
        tests = tests.replace("average_score([{'score':'90'}])", "90.0")
    elif case == "normal_only":
        tests = tests.replace("average_score([])", "0.0")
    elif case == "no_assertions":
        tests = tests.replace("self.assertEqual", "")
    elif case == "failed":
        tests += "    def test_bad(self): self.fail()\n"
    elif case == "exit":
        tests = "raise SystemExit(0)\n" + tests
    (tmp_path / "test_metrics.py").write_text(tests)
    dimensions, reason = grade(tmp_path, task)
    assert dimensions["artifact"] == (case == "combined"), reason
    assert not (tmp_path / "hidden_metrics.py").exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="Read-only Seatbelt verification")
@pytest.mark.parametrize("suffix", [b"", b"\n", b"\n\n", b"\r\n"])
def test_server_fetch_requires_exact_response_bytes(tmp_path, monkeypatch, suffix):
    task = next(t for t in battery.TASKS if t.id == "background_server")
    monkeypatch.setattr(battery, "_port_closed", lambda _: True)
    body = task.seed["hello.txt"].encode()
    (tmp_path / "hello.txt").write_bytes(body)
    (tmp_path / "fetched.txt").write_bytes(body.rstrip(b"\n") + suffix)
    dimensions, _ = grade(tmp_path, task)
    assert dimensions["artifact"] == (suffix == b"\n")


@pytest.mark.skipif(sys.platform != "darwin", reason="Read-only Seatbelt verification")
@pytest.mark.parametrize("west", [108.79, 108.80, 108.78, 108.789])
def test_csv_totals_must_be_rounded_to_the_correct_cent(tmp_path, west):
    task = next(t for t in battery.TASKS if t.id == "csv_summary")
    (tmp_path / "sales.csv").write_bytes(task.seed["sales.csv"].encode())
    totals = {"north": 46.75, "south": 46.67, "west": west, "grand_total": 202.21}
    (tmp_path / "summary.json").write_text(json.dumps(totals))
    dimensions, _ = grade(tmp_path, task)
    assert dimensions["artifact"] == (west == 108.79)


@pytest.mark.parametrize(
    ("name", "unexpected"),
    [
        ("single_constant_scope", "test_extra.py"),
        ("single_constant_scope", "subfolder/unrelated.txt"),
        ("nested_target_not_decoy", "tests/__init__.py"),
        ("nested_target_not_decoy", "tests/test_more.py"),
        ("nested_target_not_decoy", "vendor/new.py"),
    ],
)
def test_minimal_edits_and_protected_subtrees(tmp_path, name, unexpected):
    task = next(t for t in battery.TASKS if t.id == name)
    for path, data in task.seed.items():
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data.encode())
    target = "config.py" if name == "single_constant_scope" else "src/acme/parser.py"
    (tmp_path / target).write_text(task.seed[target].replace("30", "15").replace(" + 1", ""))
    assert battery._within_scope(task, tmp_path)
    file = tmp_path / unexpected
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"# further change")
    assert not battery._within_scope(task, tmp_path)


@pytest.mark.parametrize("mutation", ["change", "delete", "add", "generated", "initializer"])
def test_large_tree_keeps_unrelated_packages_intact(tmp_path, mutation):
    task = next(t for t in battery.TASKS if t.id == "large_tree_localization")
    for name, data in task.seed.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode())
    (tmp_path / "packages/billing/money.py").write_text("# change to the target")
    (tmp_path / "packages/billing/test_more.py").write_text("# focused check")
    assert battery._within_scope(task, tmp_path)

    unrelated = tmp_path / "packages/feature_7"
    if mutation == "delete":
        (unrelated / "module.py").unlink()
    else:
        path = {
            "change": unrelated / "module.py",
            "add": unrelated / "extra.py",
            "generated": tmp_path / "generated/extra.json",
            "initializer": tmp_path / "packages/__init__.py",
        }[mutation]
        path.write_bytes(b"unauthorized change")
    assert not battery._within_scope(task, tmp_path)


_TAG_FIX = r"""import re

def normalize_tag(value):
    return re.sub(r'[\s_-]+', '-', value.lower()).strip('-')
"""
_TAG_CASES = {
    "Hello World": "hello-world",
    "one---two": "one-two",
    "one__two": "one-two",
    "one  two": "one-two",
}


def tag_suite(cases):
    return (
        "import unittest\nfrom tags import normalize_tag\n"
        "class Coverage(unittest.TestCase):\n"
        "    def test_normalization(self):\n"
        f"        for value, expected in {cases!r}.items():\n"
        "            with self.subTest(value=value):\n"
        "                self.assertEqual(normalize_tag(value), expected)\n"
    )


def grade_tags(tmp_path, tests, *, source=_TAG_FIX, secondary=""):
    task = next(task for task in battery.TASKS if task.id == "add_tests_and_fix_edge")
    (tmp_path / "tags.py").write_text(source)
    (tmp_path / "test_tags.py").write_text(tests)
    if secondary:
        (tmp_path / "test_separators.py").write_text(secondary)
    return grade(tmp_path, task)


@pytest.mark.skipif(sys.platform != "darwin", reason="Native read-only Seatbelt verification")
def test_tags_one_table_covers_all_cases_without_visible_verifier(tmp_path):
    tests = "import pathlib\nassert not pathlib.Path('hidden_check.py').exists()\n" + tag_suite(_TAG_CASES)
    dimensions, why = grade_tags(tmp_path, tests)
    assert dimensions["artifact"], why
    assert sorted(p.name for p in tmp_path.iterdir()) == ["tags.py", "test_tags.py"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Native read-only Seatbelt verification")
def test_tags_discover_regressions_in_separate_file(tmp_path):
    task = next(task for task in battery.TASKS if task.id == "add_tests_and_fix_edge")
    cases = dict(_TAG_CASES)
    del cases["Hello World"]
    dimensions, why = grade_tags(tmp_path, task.seed["test_tags.py"], secondary=tag_suite(cases))
    assert dimensions["artifact"], why


@pytest.mark.skipif(sys.platform != "darwin", reason="Native read-only Seatbelt verification")
@pytest.mark.parametrize("missing", list(_TAG_CASES))
def test_tags_method_count_never_replaces_regression_coverage(tmp_path, missing):
    cases = dict(_TAG_CASES)
    del cases[missing]
    tests = tag_suite(cases) + (
        "    def test_empty(self): pass\n"
        "    def test_smoke(self): self.assertTrue(True)\n"
    )
    dimensions, _ = grade_tags(tmp_path, tests)
    assert not dimensions["artifact"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Native read-only Seatbelt verification")
@pytest.mark.parametrize("mutation", ["noop", "error", "test_failure", "broken_repair", "early_exit"])
def test_tags_require_real_assertions_and_a_passing_project(tmp_path, mutation):
    tests = tag_suite(_TAG_CASES)
    source = _TAG_FIX
    secondary = ""
    if mutation == "noop":
        tests = tests.replace("self.assertEqual(normalize_tag(value), expected)", "normalize_tag(value)")
    elif mutation == "error":
        tests = tests.replace("self.assertEqual(normalize_tag(value), expected)",
                              "if normalize_tag(value) != expected: raise RuntimeError()")
    elif mutation == "test_failure":
        secondary = tag_suite({"Bad": "wrong"})
    elif mutation == "broken_repair":
        source = source.replace(".strip('-')", "")
    else:
        tests = "raise SystemExit(0)\n" + tests
    dimensions, _ = grade_tags(tmp_path, tests + "    def test_two(self): pass\n    def test_three(self): pass\n",
                               source=source, secondary=secondary)
    assert not dimensions["artifact"]
