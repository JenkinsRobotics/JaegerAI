"""Non-reversible inputs for comparing a tool request with its approved process."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

_OVERRIDES = {
    "PYTHONOPTIMIZE",
    "PYTHONPATH",
    "PYTHONPYCACHEPREFIX",
    "PYTHONSAFEPATH",
    "PYTHONUSERBASE",
    "PYTHONSTARTUP",
    "PYTHONINSPECT",
    "BASH_ENV",
    "ENV",
    "SHELLOPTS",
    "BASHOPTS",
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
}
_SYSTEM_BINS = {
    "/bin",
    "/usr/bin",
    "/usr/local/bin",
    "/opt/homebrew/bin",
    "/Applications/Xcode.app/Contents/Developer/usr/bin",
    "/Library/Developer/CommandLineTools/usr/bin",
}


def process_input_sha256(cwd: Path, source: str) -> str:
    """Bind the exact approved command or script, including whitespace, to its launch directory."""
    return hashlib.sha256(f"{cwd.resolve()}\0{source}".encode()).hexdigest()


def _eligible_python(original: Sequence[str], env: Mapping[str, str]) -> bool:
    """Check child environment eligibility only. The loop must verify syntax and actual results.

    Assumes installed interpreters and their site packages are trusted. This does not
    attest to arbitrary scripts or to statements executed inside a child process.
    """
    if any(
        value and (key in _OVERRIDES or key.startswith(("BASH_FUNC_", "DYLD_")))
        for key, value in env.items()
    ):
        return False
    executable = original[0]
    if executable == "/bin/sh":
        prefix = re.match(
            r"[ \t]*(python3?)(?:[ \t]+-[Bu])*[ \t]+-c[ \t]", original[-1]
        )
        if not prefix:
            return False
        executable = prefix[1]
    if executable in ("python", "python3"):
        path = env.get("PATH", "")
        if not all(os.path.isabs(part) for part in path.split(os.pathsep)):
            return False
        executable = shutil.which(executable, path=path) or ""
    if not executable or not os.path.isabs(executable):
        return False
    location = Path(executable)
    resolved_sys = Path(sys.executable).resolve()
    return (
        location == Path(sys.executable)
        or location.resolve() == resolved_sys
        or (
            location.name in {"python", "python3"}
            and (
                str(location.parent) in _SYSTEM_BINS
                or location.parent == Path(sys.executable).parent
                or location.parent.resolve() == resolved_sys.parent
            )
        )
    )


def process_receipt(
    original: Sequence[str],
    argv: Sequence[str],
    cwd: Path,
    env: Mapping[str, str],
    backend: str,
) -> dict[str, str | bool]:
    """The original argv ends with the approved source for both shell and execute_code."""
    n = len(original)
    wrapper = argv[:-n]
    if (
        backend == "linux_bwrap"
        and len(wrapper) >= 3
        and wrapper[-3] == "--chdir"
        and wrapper[-1] == "--"
    ):
        # bwrap overrides Popen's cwd with the workspace root in workspace-only mode.
        cwd = Path(wrapper[-2])
    known = not wrapper or backend in {"macos_seatbelt", "linux_bwrap"}
    return {
        "process_input_sha256": process_input_sha256(cwd, original[-1]),
        "python_assertions_enabled": known
        and list(argv[-n:]) == list(original)
        and _eligible_python(original, env),
    }
