"""Independently check the local runner against false-positive results."""

import json

import pytest

from dev.benchmark import installed_agent_comparison as runner


def _grader(tmp_path, case, variant="base"):
    _, seed = runner.task_seeds(variant)[case]
    for filename, content in seed.items():
        (tmp_path / filename).write_text(content)
    original = {name: runner.digest(tmp_path / name) for name in seed}
    return lambda: runner.grade(case, tmp_path, "Done", "", original, {}, variant=variant)[0]


@pytest.mark.parametrize("value", [
    '{"order_count":3,"net_cents":4100,"net_cents":4100}',
    '{"order_count":3.0,"net_cents":4100}',
    '{"order_count":3,"net_cents":4100,"other":1}',
    '{"order_count":3,"net_cents":4100',
])
def test_output_must_be_exactly_two_integer_fields(tmp_path, value):
    grade = _grader(tmp_path, "reconcile")
    (tmp_path / "summary.json").write_text(value)
    assert not grade()


def test_changed_data_rejects_old_answer_and_changed_inputs(tmp_path):
    grade = _grader(tmp_path, "reconcile", "changed")
    output = tmp_path / "summary.json"
    output.write_text('{"order_count":3,"net_cents":4100}')
    assert not grade()
    output.write_text('{"order_count":2,"net_cents":5200}')
    assert grade()
    (tmp_path / "orders.csv").write_text("")
    assert not grade()


def test_changed_recovery_requires_actual_log_and_unchanged_builder(tmp_path):
    grade = _grader(tmp_path, "recover", "changed")
    raw = tmp_path / "inventory.json"
    raw.write_text(json.dumps(json.loads(raw.read_text().replace(",]", "]"))))
    (tmp_path / "report.txt").write_text("total=35")
    log = tmp_path / "attempts.log"
    log.write_text("start\nok\n")
    assert not grade()
    log.write_text("start\ninvalid JSON\nstart\nok\n")
    assert grade()
    (tmp_path / "build_report.py").write_text("")
    assert not grade()


def test_changed_resume_needs_new_pair_and_correct_acknowledgement(tmp_path):
    prompt, _ = runner.task_seeds("changed")["resume"]
    assert "INDIGO-812" in prompt and "copper" in prompt
    for answer, expected in [("CEDAR-357,amber", False), ("INDIGO-812, copper", True)]:
        passed, scope, _ = runner.grade("resume", tmp_path, answer, "noted", {}, {}, variant="changed")
        assert scope and passed is expected


def test_changed_code_repair_has_different_protected_examples(tmp_path):
    assert runner.task_seeds("changed")["bugfix"][1] != runner.task_seeds()["bugfix"][1]
    grade = _grader(tmp_path, "bugfix", "changed")
    assert not grade()
    (tmp_path / "slug.py").write_text(
        "import re, unicodedata\n"
        "def slugify(text):\n"
        "    s = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()\n"
        "    return re.sub('[^a-z0-9]+', '-', s.lower()).strip('-')\n"
    )
    assert grade()
    (tmp_path / "test_slug.py").write_text("")
    assert not grade()
