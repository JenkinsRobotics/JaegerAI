# Adapted from Hermes Agent (NousResearch/hermes-agent, MIT): approval/detection/hermes_store.py
# See THIRD_PARTY_NOTICES.md and licenses/Hermes-Agent-MIT.txt.
"""Shell-path patterns for the Jaeger home (~/.jaeger) and its protected stores."""

from __future__ import annotations

import re

SHELL_RC_FILES: frozenset[str] = frozenset({
    ".bashrc", ".bash_profile", ".bash_login", ".profile",
    ".zshrc", ".zprofile", ".zshenv", ".zlogin",
    ".kshrc", ".cshrc", ".tcshrc", ".fishrc",
    ".config/fish/config.fish",
})

PROTECTED_STORE_SUBPATHS: tuple[str, ...] = (
    "state.db", "sessions", "vault", "secrets", "tokens", "auth", "config.yaml", "config.json",
)

_AGENT_HOME_ROOT = (
    r'(?:~/(?:\.jaeger|\.hermes)|(?:\$home|\$\{home\})/(?:\.jaeger|\.hermes)'
    r'|(?:\$jaeger_home|\$\{jaeger_home\}|\$hermes_home|\$\{hermes_home\}))'
)
_PATH_WORD_END = r"""["']?(?=[\s"'`;|&<>()]|$)"""

_JAEGER_STORE_FILE = (
    _AGENT_HOME_ROOT + r'/(?:' + '|'.join(
        re.escape(sub) + (r'(?:-wal|-shm|-journal)?' if sub.endswith('.db') else r"""(?:/[^\s"'`;|&<>()]*)?""")
        for sub in PROTECTED_STORE_SUBPATHS
    ) + r')' + _PATH_WORD_END
)

_JAEGER_STORE_ROOT = (
    _AGENT_HOME_ROOT + r'/(?:' + '|'.join(
        re.escape(sub) + (
            r'(?:-wal|-shm|-journal)?' if sub.endswith('.db')
            else r'/?' if sub == 'sessions' else r"""(?:/[^\s"'`;|&<>()]*)?"""
        )
        for sub in PROTECTED_STORE_SUBPATHS
    ) + r')' + _PATH_WORD_END
)

_JAEGER_HOME_BARE = rf'{_AGENT_HOME_ROOT}/?\*?{_PATH_WORD_END}'
_JAEGER_STORE_PATH = rf'(?:{_JAEGER_STORE_FILE}|{_JAEGER_HOME_BARE})'

# Internal aliases used by patterns.py
_HERMES_STORE_FILE = _JAEGER_STORE_FILE
_HERMES_STORE_ROOT = _JAEGER_STORE_ROOT
_HERMES_HOME_BARE = _JAEGER_HOME_BARE
_HERMES_STORE_PATH = _JAEGER_STORE_PATH
