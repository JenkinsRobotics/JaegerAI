"""Make the standalone room_tv scripts importable as they are when run directly."""

import sys
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)


def pytest_configure(config):
    inserted = _SCRIPT_DIR not in sys.path
    if inserted:
        # Append so these scripts never shadow installed or repository packages.
        sys.path.append(_SCRIPT_DIR)

    def restore():
        if inserted and _SCRIPT_DIR in sys.path:
            sys.path.remove(_SCRIPT_DIR)

    config.add_cleanup(restore)
