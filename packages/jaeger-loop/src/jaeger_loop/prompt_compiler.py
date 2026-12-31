"""Unified prompt compiler for direct, group, and worker turns.

Internal reuse: declared-fragment registry and sub-agent preamble adapted from
Jenkins Robotics jaeger-module-agent (jaeger_agent/prompts/assemble.py and
jaeger_agent/prompts/context_blocks.py, commit
cb7082b44af674b3f6d98b7be42792e6b69d6872, Apache-2.0).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from jaeger_contracts.context_receipt import (
    ContextReceipt,
    ContextSectionReceipt,
    estimate_section_tokens,
)

from .turn_policy import (
    TurnPolicyDecision,
    build_milestone_update_rule,
    evaluate_turn_policy,
)

PromptKind = Literal["direct", "group", "worker"]

# Adapted from jaeger-module-agent/jaeger_agent/prompts/assemble.py (Apache-2.0)
WORKER_PREAMBLE = (
    "You are a focused worker spawned by Jaeger to complete a single task. "
    "Work the task end-to-end with real tool calls, then summarize the verified "
    "result concisely for the Lead."
)


@dataclass(frozen=True)
class PromptSection:
    """One named section of a compiled system prompt."""

    name: str
    text: str
    kind: str = "framework"
    source: str = ""
    tokens: int = 0

    def with_tokens(self) -> PromptSection:
        if self.tokens > 0 or not self.text.strip():
            return self
        return PromptSection(
            name=self.name,
            text=self.text,
            kind=self.kind,
            source=self.source,
            tokens=estimate_section_tokens(self.text),
        )


@dataclass(frozen=True)
class CompiledPrompt:
    """Result of compiling a turn's prompt, allowed tools, policy, and context receipt."""

    sections: list[PromptSection]
    tools: tuple[str, ...]
    policy: str
    kind: PromptKind = "direct"

    @property
    def text(self) -> str:
        return "\n\n".join(s.text.strip() for s in self.sections if s.text.strip())

    @property
    def receipt(self) -> ContextReceipt:
        entries = tuple(
            ContextSectionReceipt(
                name=s.name,
                tokens=s.tokens if s.tokens > 0 else estimate_section_tokens(s.text),
            )
            for s in self.sections
            if s.text.strip()
        )
        return ContextReceipt(
            sections=entries,
            total_tokens=sum(e.tokens for e in entries),
            policy=self.policy,
        )


def _normalize_sections(
    items: Sequence[tuple[str, str] | PromptSection],
    *,
    default_kind: str = "framework",
) -> list[PromptSection]:
    out: list[PromptSection] = []
    for item in items:
        if isinstance(item, PromptSection):
            sec = item.with_tokens()
        else:
            name, text = item
            sec = PromptSection(name=str(name), text=str(text or ""), kind=default_kind).with_tokens()
        if sec.text.strip():
            out.append(sec)
    return out


def compile_prompt(
    kind: PromptKind,
    *,
    prompt: str = "",
    base_sections: Sequence[tuple[str, str] | PromptSection] = (),
    available_tools: Sequence[str] = (),
    domain_guidance: str = "",
    capability_tail: str = "",
    milestone_updates: bool = True,
    extra_sections: Sequence[tuple[str, str] | PromptSection] = (),
    tools_enabled: bool = True,
) -> CompiledPrompt:
    """Compile prompt sections, tool allowlist, policy, and ContextReceipt for a turn.

    Contract: compile_prompt(kind, ...) -> CompiledPrompt{sections, tools, policy}.
    """
    sections: list[PromptSection] = []
    clean_tools = tuple(str(t).strip() for t in available_tools if str(t).strip())

    if kind == "worker":
        base_list = _normalize_sections(base_sections, default_kind="instance")
        if not any(s.name == "worker_preamble" for s in base_list):
            sections.append(
                PromptSection(
                    name="worker_preamble",
                    text=WORKER_PREAMBLE,
                    kind="framework",
                    source="jaeger_loop.prompt_compiler",
                ).with_tokens()
            )
        sections.extend(base_list)
        if domain_guidance.strip():
            sections.append(PromptSection(name="domain_guidance", text=domain_guidance, kind="dynamic").with_tokens())
        sections.extend(_normalize_sections(extra_sections, default_kind="dynamic"))
        if capability_tail.strip():
            sections.append(PromptSection(name="capability_tail", text=capability_tail, kind="dynamic").with_tokens())
        return CompiledPrompt(
            sections=sections,
            tools=clean_tools if tools_enabled else (),
            policy="worker" if tools_enabled else "worker_no_tools",
            kind="worker",
        )

    decision: TurnPolicyDecision = evaluate_turn_policy(prompt)

    if kind == "group":
        sections.extend(_normalize_sections(base_sections, default_kind="instance"))
        if domain_guidance.strip() and tools_enabled:
            sections.append(PromptSection(name="domain_guidance", text=domain_guidance, kind="dynamic").with_tokens())
        sections.extend(_normalize_sections(extra_sections, default_kind="dynamic"))
        if capability_tail.strip():
            sections.append(PromptSection(name="capability_tail", text=capability_tail, kind="dynamic").with_tokens())
        effective_tools = clean_tools if (tools_enabled and decision.allow_tools) else ()
        policy = "group" if effective_tools else ("group_no_tools" if not tools_enabled else f"group_{decision.policy}")
        return CompiledPrompt(
            sections=sections,
            tools=effective_tools,
            policy=policy,
            kind="group",
        )

    sections.extend(_normalize_sections(base_sections, default_kind="framework"))
    if decision.allow_tools:
        if domain_guidance.strip():
            sections.append(PromptSection(name="domain_guidance", text=domain_guidance, kind="dynamic").with_tokens())
        if milestone_updates:
            rule = build_milestone_update_rule(decision)
            if rule:
                sections.append(
                    PromptSection(
                        name="milestone_policy",
                        text=rule,
                        kind="framework",
                        source="jaeger_loop.turn_policy",
                    ).with_tokens()
                )
    sections.extend(_normalize_sections(extra_sections, default_kind="dynamic"))
    if capability_tail.strip():
        sections.append(PromptSection(name="capability_tail", text=capability_tail, kind="dynamic").with_tokens())

    return CompiledPrompt(
        sections=sections,
        tools=clean_tools if (tools_enabled and decision.allow_tools) else (),
        policy=decision.policy if tools_enabled else f"{decision.policy}_no_tools",
        kind="direct",
    )


__all__ = [
    "WORKER_PREAMBLE",
    "CompiledPrompt",
    "PromptKind",
    "PromptSection",
    "compile_prompt",
]
