"""Prepare the tools and request-scoped guidance needed to collect evidence."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .request_scope import requests_test_run

if TYPE_CHECKING:
    from .loop import AgentLoop
    from .task_evidence import TaskEvidence
    from .turn import TurnContext


def attach_proof_hints(
    loop: AgentLoop, ctx: TurnContext, proof: TaskEvidence, available_tool_names: set[str], request: str,
) -> None:
    if "shell" in available_tool_names and not proof.command and requests_test_run(request):
        loop._promote_tools(["shell"], max_total=24)
        ctx.messages[-1]["content"] += (
            "\n\nFor the requested test run, follow the active permissions. Batch independent reads, "
            "then use shell to run the relevant suite once. Avoid extra planning calls for a simple check. "
            "Avoid creating cache files (for pytest use -p no:cacheprovider when compatible). "
            "Report the observed result or blocker."
        )
    if not (proof.root and (proof.names or proof.command or proof.reads or proof.interaction)):
        return
    if proof.interaction and not {"pty_send", "pty_start"}.issubset(available_tool_names):
        proof.interaction = None
    if proof.answer or proof.names or proof.reads or proof.interaction:
        ctx.metadata["_pending_verification"] = True
    loop._middlewares.append(proof)
    if hint := proof.read_hint(available="read_file" in available_tool_names):
        loop._promote_tools(["read_file"], max_total=24)
        ctx.messages[-1]["content"] += "\n\n" + hint
    if proof.names:
        ctx.messages[-1]["content"] += "\n\n" + proof.path_hint()
    if proof.awaiting_run and "shell" in available_tool_names:
        loop._promote_tools(["shell"], max_total=24)
        ctx.messages[-1]["content"] += "\n\n" + proof.repair_hint(loop._workspace, False, True)
