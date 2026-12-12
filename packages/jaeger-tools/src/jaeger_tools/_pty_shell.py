"""POSIX child bootstrap for the interactive owner shell.

Run with isolated Python, no site imports, and exactly one inherited directory
descriptor. Keeping this outside the Gateway process avoids threaded preexec_fn.
"""

from __future__ import annotations

import os
import sys


def main() -> None:
    import fcntl
    import termios

    directory = int(sys.argv[1])
    os.fchdir(directory)
    os.close(directory)
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    # Keep normal jobs in the single managed process group. POSIX sh reads ENV
    # during startup. macOS sh (bash) initializes job control *after* reading
    # ENV, so set the option once more at its first interactive prompt.
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b"set +m; unset ENV; exec 3<&-\n")
    os.close(write_fd)
    if read_fd != 3:
        os.dup2(read_fd, 3)
        os.close(read_fd)
    os.set_inheritable(3, True)
    os.environ["ENV"] = "/dev/fd/3"
    os.environ["PROMPT_COMMAND"] = "set +m; set +H; unset PROMPT_COMMAND"
    os.execv("/bin/sh", ["sh", "-i"])


if __name__ == "__main__":
    main()
