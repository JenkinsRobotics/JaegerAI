"""Token/AST-level shell pipeline safety classifier (zero substring-glob false positives).

Splits compound shell commands (`;`, `&&`, `||`, `|`, `|&`) with `shlex` so safe
developer commands like `curl -fsS http://127.0.0.1:34176/ | cmp a.html - && git status --short`
are NEVER falsely blocked by naive `*curl*|*sh*` globs, while genuine pipe-to-shell
and destructive/external mutations remain fail-closed.
"""

from __future__ import annotations

import logging
import shlex
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_FETCH_BINS = frozenset({"curl", "wget", "fetch", "http", "xh"})
_SHELL_SINKS = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh",
    "python", "python3", "perl", "ruby", "node", "pwsh", "powershell",
})
_WRAPPER_BINS = frozenset({"env", "sudo", "doas", "nohup", "command", "exec", "time"})
_PIPE_OPS = frozenset({"|", "|&"})
_LIST_OPS = frozenset({";", "&&", "||", "&", "\n"})


@dataclass(frozen=True)
class CommandAstVerdict:
    pipe_to_shell: bool
    external_git_push: bool
    force_git_push: bool
    destructive_rm_root: bool
    reason: str = ""

    @property
    def is_safe_local_dev(self) -> bool:
        return not (self.pipe_to_shell or self.external_git_push or self.force_git_push or self.destructive_rm_root)


def _split_shell_tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars="|&;()\n")
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        logger.debug("Unbalanced quotes in shell command; falling back to conservative split", exc_info=True)
        return command.split()


def _effective_binary(stage: list[str]) -> str:
    idx = 0
    while idx < len(stage):
        tok = stage[idx]
        if "=" in tok and not tok.startswith("-") and tok.split("=", 1)[0].isidentifier():
            idx += 1
            continue
        base = Path(tok).name.lower()
        if base in _WRAPPER_BINS:
            idx += 1
            while idx < len(stage) and stage[idx].startswith("-"):
                idx += 1
            continue
        return base
    return ""


def _split_pipelines(tokens: list[str]) -> list[list[list[str]]]:
    """Return list of pipelines, each a list of pipe-connected command stages."""
    pipelines: list[list[list[str]]] = []
    cur_pipe: list[list[str]] = []
    cur_stage: list[str] = []
    for tok in tokens:
        if tok in _LIST_OPS:
            if cur_stage:
                cur_pipe.append(cur_stage)
                cur_stage = []
            if cur_pipe:
                pipelines.append(cur_pipe)
                cur_pipe = []
        elif tok in _PIPE_OPS:
            if cur_stage:
                cur_pipe.append(cur_stage)
                cur_stage = []
        else:
            cur_stage.append(tok)
    if cur_stage:
        cur_pipe.append(cur_stage)
    if cur_pipe:
        pipelines.append(cur_pipe)
    return pipelines


def inspect_command_ast(command: str) -> CommandAstVerdict:
    """Analyze a shell command by tokenizing its actual pipelines and command stages."""
    tokens = _split_shell_tokens(command or "")
    pipelines = _split_pipelines(tokens)
    pipe_to_shell = False
    external_git_push = False
    force_git_push = False
    destructive_rm_root = False
    reasons: list[str] = []

    for pipeline in pipelines:
        saw_fetch = False
        for stage in pipeline:
            binary = _effective_binary(stage)
            if not binary:
                continue
            if saw_fetch and binary in _SHELL_SINKS:
                pipe_to_shell = True
                reasons.append(f"pipe remote fetch directly into {binary}")
            if binary in _FETCH_BINS:
                saw_fetch = True
            if binary == "git" and "push" in stage[1:]:
                external_git_push = True
                if any(arg in ("-f", "--force", "--force-with-lease") or arg.startswith("--force=") for arg in stage[1:]):
                    force_git_push = True
                    reasons.append("force git push")
                else:
                    reasons.append("external git push")
            if binary == "rm":
                flags = "".join(a[1:] for a in stage[1:] if a.startswith("-") and not a.startswith("--"))
                recursive = "r" in flags.lower() or "--recursive" in stage[1:]
                targets = [a for a in stage[1:] if not a.startswith("-")]
                if recursive and any(t in ("/", "/*", "~", "~/", "$HOME", "${HOME}") for t in targets):
                    destructive_rm_root = True
                    reasons.append("destructive recursive rm targeting root/home")

    return CommandAstVerdict(
        pipe_to_shell=pipe_to_shell,
        external_git_push=external_git_push,
        force_git_push=force_git_push,
        destructive_rm_root=destructive_rm_root,
        reason="; ".join(dict.fromkeys(reasons)),
    )


__all__ = ["CommandAstVerdict", "inspect_command_ast"]
