"""Translate explicit offline preservation requests into read-only inputs."""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path

_PRESERVE = re.compile(
    r"\b(?:without (?:changing|editing|modifying|touching)|(?:do not|don't|never) "
    r"(?:change|edit|modify|touch)|preserve)\s+(?:(?:the|any|existing)\s+)*"
    r"((?:tests?|vendor|generated)(?:\s+(?:or|and)\s+(?:tests?|vendor|generated))*)\b",
    re.IGNORECASE,
)
_TEST = re.compile(r"(?:tests?|test_.+|.+_test\.\w+|.+\.(?:test|spec)\.\w+)", re.I)


def protected_inputs(workspace: Path, prompt: str) -> tuple[Path, ...]:
    categories = {word.lower() for group in _PRESERVE.findall(prompt) for word in group.split()}
    if not categories:
        return ()
    paths: list[Path] = []
    tests = bool({"test", "tests"} & categories)
    dirs = {"vendor", "generated"} & categories

    def fail(exc: OSError) -> None:
        raise PermissionError("Unable to inventory protected project inputs.") from exc

    root = workspace.resolve()
    for base, folders, files in os.walk(root, onerror=fail):
        for name in [*folders, *files]:
            if name.lower() in dirs or (tests and _TEST.fullmatch(name)):
                path = Path(base) / name
                paths.append(path)
                if name in folders:
                    folders.remove(name)
        folders[:] = [name for name in folders if name not in {".git", ".jaeger", "node_modules", ".venv", "__pycache__"}]
        if len(paths) > 256:
            # Keep existing protections when a native policy would exceed process limits.
            return (root,)
    return tuple(paths)


class PreservingSandbox:
    """Use the same input set for shell, Python snippets and managed terminals."""

    def __init__(self, sandbox, paths: tuple[Path, ...]):
        self._sandbox = sandbox
        self.name = sandbox.name
        self.workspace_only = True
        self.allow_loopback = getattr(sandbox, "allow_loopback", False)
        self.paths = paths

    def prepare(self, command, profile):
        return self._sandbox.prepare(command, replace(
            profile, read_only_subpaths=(*profile.read_only_subpaths, *self.paths),
        ))
