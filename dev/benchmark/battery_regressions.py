"""Check the repaired project and whether its tests detect individual regressions.

All generated programs run inside the battery's existing read-only OS sandbox.
"""

from __future__ import annotations

import shlex

COMPLETE = "project check completed"


def probe(module: str, source: str) -> str:
    # Load the standard library before the project. Keep checks off disk.
    program = (
        "import csv, json, os, re, sys, unittest\n"
        "sys.path.insert(0, os.getcwd())\n"
        f"import {module}\n"
        + source
        + f"\nprint({COMPLETE!r})\n"
    )
    return "python3 -I -S -B -c " + shlex.quote(program)


def _tag_mutations(seed):
    # Change one behavior at a time. The baseline includes lowering mixed-case
    # words separated by a single space. Extra whitespace must also be tested.
    return {
        "original implementation": seed["tags.py"],
        "baseline": (
            "def normalize_tag(value):\n"
            "    if re.fullmatch(r'[^\\s_-]+ [^\\s_-]+', value): return value.replace(' ', '-')\n"
            "    return repaired(value)\n"
        ),
        "hyphens": r"""
def normalize_tag(value):
    return re.sub(r'[\s_]+', '-', value.lower().strip(' _\t\r\n')) if '-' in value else repaired(value)
""",
        "underscores": r"""
def normalize_tag(value):
    return re.sub(r'[\s-]+', '-', value.lower()).strip('-') if '_' in value else repaired(value)
""",
        "whitespace": r"""
def normalize_tag(value):
    if any(c.isspace() for c in value):
        return re.sub(r'[_-]+', '-', value.strip().lower()).strip('-').replace(' ', '-')
    return repaired(value)
""",
    }


def _metrics_mutations():
    return {
        "empty rows": (
            "def average_score(rows):\n"
            "    return repaired(rows) if rows else 1.0\n"
        ),
        "nonempty rows": (
            "def average_score(rows):\n"
            "    return repaired(rows) + 1.0 if rows else repaired(rows)\n"
        ),
    }


def checks(task):
    """An assertion must distinguish each regression from the passing repair."""
    if task.id == "add_tests_and_fix_edge":
        module, function, mutations = "tags", "normalize_tag", _tag_mutations(task.seed)
    elif task.id == "long_pipeline_artifact":
        module, function, mutations = "metrics", "average_score", _metrics_mutations()
    else:
        raise ValueError(f"No regression checks for {task.id}")
    yield "hidden behavior", task.verify
    suite = (
        "suite = unittest.TestLoader().discover('.')\n"
        "result = unittest.TestResult()\n"
        "suite.run(result)\n"
        "assert not result.errors and not result.unexpectedSuccesses\n"
    )
    yield "project tests", probe(
        module,
        suite + "assert result.wasSuccessful() and result.testsRun > len(result.skipped) + len(result.expectedFailures)\n",
    )
    for behavior, implementation in mutations.items():
        yield f"regression coverage for {behavior}", probe(
            module,
            f"repaired = {module}.{function}\n"
            + implementation
            + f"\n{module}.{function} = {function}\n"
            + suite
            + "assert result.failures\n",
        )
