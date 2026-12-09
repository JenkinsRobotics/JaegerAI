"""Modular Gateway platform tool registration orchestrator."""

from __future__ import annotations

from .tools import register_all_platform_tools


def register_platform_tools(self) -> None:
    """Expose Droid Mode, VR Avatar, Minecraft, JP01, YouTube Studio, Skills, Subagents, Search & Goals to AgentLoop."""
    register_all_platform_tools(self)


__all__ = ["register_platform_tools"]
