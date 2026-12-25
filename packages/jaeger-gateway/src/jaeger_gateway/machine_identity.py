"""Dynamic host/machine display name resolution (never hardcoded)."""

from __future__ import annotations

import functools
import logging
import socket
import subprocess
import sys

logger = logging.getLogger(__name__)


@functools.lru_cache(maxsize=1)
def resolve_machine_name() -> str:
    """Resolve the human-friendly host/machine name dynamically from the OS."""
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["scutil", "--get", "ComputerName"],
                capture_output=True,
                text=True,
                timeout=0.5,
                check=False,
            )
            name = (proc.stdout or "").strip()
            if proc.returncode == 0 and name:
                return name
        except (OSError, subprocess.SubprocessError):
            logger.debug("scutil ComputerName lookup failed; falling back to hostname", exc_info=True)
    try:
        host = socket.gethostname().split(".")[0].strip()
        if host:
            return host
    except OSError:
        logger.debug("socket.gethostname lookup failed; falling back to localhost", exc_info=True)
    return "localhost"


_resolve_machine_name = resolve_machine_name
