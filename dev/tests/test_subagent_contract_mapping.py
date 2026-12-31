"""Verify every registered Gateway tool cited in docs/subagent-contract.md exists."""

from __future__ import annotations

import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CONTRACT_DOC = REPO_ROOT / "docs" / "subagent-contract.md"
TOOLS_DIR = REPO_ROOT / "packages" / "jaeger-gateway" / "src" / "jaeger_gateway" / "tools"


def test_subagent_contract_preserves_v1_names_and_maps_to_registered_tools() -> None:
    doc = CONTRACT_DOC.read_text(encoding="utf-8")
    for v1_name in ("delegate", "call_agent", "run_team", "get_agent_result"):
        assert v1_name in doc, f"Missing jaeger.subagent.v1 name {v1_name} in docs/subagent-contract.md"
    assert "correspondences, not aliases" in doc.lower()

    registered: set[str] = set()
    reg_re = re.compile(r'reg\(\s*"([a-z0-9_]+)"')
    for py_file in TOOLS_DIR.glob("*.py"):
        registered.update(reg_re.findall(py_file.read_text(encoding="utf-8")))

    for tool_name in ("delegate_task", "coordinate_bots", "assignment_status", "delegate_status"):
        assert tool_name in doc, f"Expected registered tool {tool_name} cited in docs/subagent-contract.md"
        assert tool_name in registered, f"Cited tool {tool_name} not registered in gateway tools"
