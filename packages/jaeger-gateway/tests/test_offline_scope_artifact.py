"""Deliverable-scoped network rules are requirements on the code, not an offline request.

Regression for JRAEF A1 pilot 1 (team-e10628): the packet line
"no network calls from the solution" made Jaeger refuse with local_model_required.
"""

import pytest
from jaeger_gateway.client_controls import offline_scope

JRAEF_LINE = (
    "Rules: no paid routes; no ChatGPT/Codex; no network calls from the solution; "
    "no pushes or publication; Python 3 standard library only."
)


@pytest.mark.parametrize(
    "prompt",
    [
        JRAEF_LINE,
        "The solution must make no network calls.",
        "The code must never access the network.",
        "Do not use the internet in the solution.",
        "Fix the recorder. No network requests in the implementation.",
    ],
)
def test_artifact_scoped_rules_do_not_force_offline(prompt):
    assert offline_scope(prompt) == ""


@pytest.mark.parametrize(
    "prompt",
    [
        "No network calls.",
        "No network calls from the code or from you.",
        "No network calls from the solution. Work offline.",
        "The solution makes no network calls; no network access for you either.",
        "no network access; tests must pass",
        "Don't use the internet. Fix the program.",
        "Work offline. Fix the code.",
        "Do not access localhost. Work offline. Start a local server.",
    ],
)
def test_agent_restrictions_still_force_offline(prompt):
    assert offline_scope(prompt) == "offline"
