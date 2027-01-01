"""Diagnostic wording must not silently demote requested test execution."""

import pytest
from jaeger_gateway.runtime_modules.slash_catalog import expand_workflow_slash_command


@pytest.mark.parametrize("prompt", [
    "The app is broken. Investigate and run the focused tests.",
    "The backend crashes. Run the unit tests and report.",
])
def test_diagnostic_with_explicit_test_request_keeps_existing_session_mode(prompt):
    assert expand_workflow_slash_command(prompt) is None


@pytest.mark.parametrize("prompt", [
    "The app is broken. Do not run the tests.",
    "The app is broken. Explain how to run the tests.",
    "/debug the broken app and run tests",
    "/plan run the unit tests",
    "The app is broken. Read-only review. Run the tests.",
])
def test_diagnostic_read_only_override_is_preserved(prompt):
    assert expand_workflow_slash_command(prompt)[1]["read_only_turn"]
