"""Unit tests for Jaeger's Paperclip-inspired framework-agnostic agent adapter layer."""

from __future__ import annotations

from pathlib import Path

from jaeger_orchestration.paperclip_adapters import (
    AdapterExecutionContext,
    AdapterRegistry,
    CliAgentAdapter,
    build_default_adapter_registry,
)


def test_default_registry_lists_core_adapters() -> None:
    reg = build_default_adapter_registry()
    types = {row["adapter_type"] for row in reg.list_adapters(probe=False)}
    assert {"hermes_cli", "antigravity_cli", "codex_local", "process_cli", "http_agent"} <= types


def test_process_cli_executes_in_local_workspace(tmp_path: Path) -> None:
    reg = build_default_adapter_registry()
    ctx = AdapterExecutionContext(
        run_id="run_test_1",
        task_id="tb_123",
        prompt="pwd && echo $JAEGER_TASK_ID",
        cwd=str(tmp_path),
        timeout_s=10.0,
    )
    res = reg.execute("process_cli", ctx)
    assert res.ok is True
    assert res.exit_code == 0
    assert tmp_path.name in res.output
    assert "tb_123" in res.output


def test_budget_hard_stop_blocks_execution(tmp_path: Path) -> None:
    reg = build_default_adapter_registry()
    reg.set_budget("hermes-worker", 1.00)
    reg.record_spend("hermes-worker", 1.05)
    ctx = AdapterExecutionContext(run_id="run_test_2", prompt="echo hi", cwd=str(tmp_path))
    res = reg.execute("process_cli", ctx, agent_id="hermes-worker")
    assert res.ok is False
    assert res.error_family == "budget_exceeded"


def test_missing_binary_reports_configuration_error(tmp_path: Path) -> None:
    reg = AdapterRegistry()
    reg.register(
        CliAgentAdapter(
            adapter_type="missing_agent",
            label="Missing",
            binary_candidates=["/nonexistent/path/to/agent_xyz"],
        )
    )
    ctx = AdapterExecutionContext(run_id="run_test_3", prompt="hi", cwd=str(tmp_path))
    res = reg.execute("missing_agent", ctx)
    assert res.ok is False
    assert res.error_family == "configuration"
