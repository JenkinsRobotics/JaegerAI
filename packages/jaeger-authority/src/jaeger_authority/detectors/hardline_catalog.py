# Adapted from Hermes Agent (NousResearch/hermes-agent, MIT): approval/detection/patterns.py
# See THIRD_PARTY_NOTICES.md and licenses/Hermes-Agent-MIT.txt.
"""Dangerous-command detection: normalization, tokenizing, and pattern tables.

Pure command classification for :mod:`approval.gate` — no approval state, config reads, or
prompting live here.
"""

import bisect
import fnmatch
import functools
import os
import re
import shlex
import tempfile
import unicodedata

from .jaeger_store import SHELL_RC_FILES
from . import parser_budget as _parser_budget
from .parser_budget import _scan_backtick_end, _scan_dollar_paren_end, _scan_shell
from .ansi_c import _is_shell_comment_start, expand_ansi_c_quotes
from .git_options import _GIT, _GIT_PUSH, _GIT_PUSH_ARGS, _join_escaped_word_chars
from .config_set import _HERMES_CONFIG_SET_APPROVAL_POLICY
from .env_split import _env_split_payload
from .fetch_exec import (
    _PIPE_PATH_PREFIX_RE,
    _PIPE_WRAPPERS_RE,
    DownloadThenRunMatcher,
    heredoc_scan_sources,
)
from .grep_spans import _grep_safe_detection_variant, _quoted_grep_pattern_spans  # re-exported
from .jaeger_store import _HERMES_HOME_BARE, _HERMES_STORE_FILE, _HERMES_STORE_PATH, _HERMES_STORE_ROOT
from .home_fold import _rewrite_resolved_hermes_home, _rewrite_resolved_user_home
from .shell_tokens import _shell_tokens_with_spans
from .windows_hardline import whatif_preview_is_real, windows_hardline_patterns, windows_whatif_strict_patterns
from .applescript import OSASCRIPT_OPAQUE_DESCRIPTION, OSASCRIPT_RISKY_DESCRIPTION, classify_osascript
from .quoted_args import unquoted_word_variant
from .quoted_newlines import _mask_quoted_newlines
from .variation_selectors import _EMOJI_RANGE, _HIDDEN_VARIATION_SELECTOR_RE
from .wmic import WmicShadowDeleteMatcher
from .remote_power import SshRemotePowerMatcher



_ANSI_ESCAPE_RE = re.compile(r"(?:[@-Z\-_]|\[[0-?]*[ -/]*[@-~])")

def _strip_ansi_escapes(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub("", text)

# Sensitive write targets, matched via ~ / $HOME / $HERMES_HOME spellings. The resolved absolute
# home is folded into these forms at detection time by _normalize_command_for_detection(), so no
# import-time path snapshot (stale once HERMES_HOME is set after import) lives in the patterns.
_SSH_SENSITIVE_PATH = r'(?:~|\$home|\$\{home\})/\.ssh(?:/|$)'
# A Hermes home: the default root or a named profile under it (profiles/<name>/ has its own config.yaml/.env).
_HERMES_HOME_DIR = (
    r'(?:~\/\.hermes/|(?:\$home|\$\{home\})/\.hermes/|(?:\$hermes_home|\$\{hermes_home\})/)'
    r'(?:profiles/[^/\s"\'`]+/)?'
)
_HERMES_ENV_PATH = (
    _HERMES_HOME_DIR + r'(?:\.op)?\.env\b'
)
# ~/.hermes/config.yaml IS the security policy (approvals.mode, yolo, allowlist) and the config cache is mtime-keyed,
# so a write takes effect mid-session. Terminal-side coverage (sed -i, tee, >, cp) pairs the file_tools deny.
_HERMES_CONFIG_PATH = (
    _HERMES_HOME_DIR + r'config\.yaml\b'
)
_PROJECT_ENV_PATH = r'(?:(?:/|\.{1,2}/)?(?:[^\s/"\'`]+/)*\.env(?:\.[^/\s"\'`]+)?)'
_PROJECT_CONFIG_PATH = r'(?:(?:/|\.{1,2}/)?(?:[^\s/"\'`]+/)*config\.yaml)'
_SHELL_RC_FILES = rf"(?:~|\$home|\$\{{home\}})/(?:{'|'.join(re.escape(f) for f in SHELL_RC_FILES)})\b"
_CREDENTIAL_FILES = r'(?:~|\$home|\$\{home\})/\.' r'(?:netrc|pgpass|npmrc|pypirc)\b'
_HOME_PREFIX = r'(?:~|\$home|\$\{home\})/'
_SECRET_FILE = (
    rf'(?:{_SSH_SENSITIVE_PATH}|{_HERMES_ENV_PATH}|{_CREDENTIAL_FILES}|{_PROJECT_ENV_PATH}(?![\w-])'
    rf'|{_HOME_PREFIX}\.(?:aws/credentials|git-credentials|config/gh/hosts\.yml|docker/config\.json|kube/config)\b'
    r'|/etc/(?:shadow|passwd)\b|\bid_(?:rsa|ed25519|ecdsa|dsa)\b)'
)
_SECRET_VAR = r'\$\{?\w*(?:key|token|secret|passwd|password|credential)\w*\}?'
# Flags whose argument becomes a request body / uploaded file. Case-sensitive: curl -D dumps headers, -f fails.
_UPLOAD_FLAG = (r'(?<!\S)(?:(?-i:-[a-zA-Z]*[dFT])|--data(?:-binary|-raw|-urlencode|-ascii)?|--form(?:-string)?'
                r'|--upload-file|--json|--post-(?:data|file)|--body-(?:data|file))')
_INVISIBLE_UNICODE_DESCRIPTION = "invisible or bidirectional Unicode control character (possible obfuscation)"
_CREDENTIAL_UPLOAD_DESCRIPTION = "upload a secret or credential file via curl/wget (possible exfiltration)"
# Global flags before a subcommand, each with an optional value. Every flag has one parse ('-' plus
# its possessive remainder, so '--x' and '--x=v' never split two ways) and a value cannot itself be a
# flag, so a long run that never reaches the subcommand fails in linear time instead of holding the
# GIL for minutes (#129281). Whole groups still backtrack to expose the target flag or verb.
_GLOBAL_FLAGS = r'(?:-\S++(?:\s++(?!-\S)\S++)?\s++)*'
# macOS: /etc, /var, /tmp, /home are symlinks to /private/*, so /private/etc/sudoers would bypass a plain
# "/etc/" check. Match both forms.
_MACOS_PRIVATE_SYSTEM_PATH = r'/private/(?:etc|var|tmp|home)/'
_SYSTEM_CONFIG_PATH = rf'(?:/etc/|{_MACOS_PRIVATE_SYSTEM_PATH})'
_SENSITIVE_WRITE_TARGET = (
    rf'(?:{_SYSTEM_CONFIG_PATH}|/dev/sd|{_SSH_SENSITIVE_PATH}|{_HERMES_ENV_PATH}|{_HERMES_CONFIG_PATH}|'
    rf'{_SHELL_RC_FILES}|{_CREDENTIAL_FILES})'
)
_USER_SENSITIVE_WRITE_TARGET = rf'(?:{_SSH_SENSITIVE_PATH}|{_SHELL_RC_FILES}|{_CREDENTIAL_FILES})'
# touch/mkdir/ln: the home-side targets only; /etc is out of their scope (#85321) and admin commands
# like `mkdir -p /etc/apt/keyrings` would be mislabelled as credential/SSH/shell-rc writes.
_HOME_SENSITIVE_WRITE_TARGET = rf'(?:{_USER_SENSITIVE_WRITE_TARGET}|{_HERMES_ENV_PATH}|{_HERMES_CONFIG_PATH})'
# Same set for touch/mkdir/ln, but a named FILE must end the shell word: `ln -s a ~/.bashrc.bak` /
# `touch ~/.bashrc.d/x` name a sibling, not the startup or credential file (`~/.ssh/` is a directory: any entry;
# a bare `~/.ssh` operand anywhere in the command names the directory itself, `~/.sshx` does not).
# A glued redirect (`touch ~/.bashrc>/dev/null`) ends the word too; the ln rule also allows trailing redirects.
_HOME_SENSITIVE_CREATE_TARGET = (
    rf'(?:{_SSH_SENSITIVE_PATH}|(?:{_HOME_PREFIX}\.ssh|{_SHELL_RC_FILES}|{_CREDENTIAL_FILES}|{_HERMES_ENV_PATH}|{_HERMES_CONFIG_PATH})'
    r'(?=["\'\s;&|)`<>]|$))'
)
_PROJECT_SENSITIVE_WRITE_TARGET = rf'(?:{_PROJECT_ENV_PATH}|{_PROJECT_CONFIG_PATH})'
# cp/mv/install: the sensitive path is a write target only as the LAST argument (destination), so
# `cp config.yaml backup.yaml` (config.yaml as SOURCE) stays out.
_COMMAND_TAIL = r'(?:\s*(?:&&|\|\||;).*)?$'
# `>`/`>>`/tee: the path is ALWAYS a write target regardless of what follows, so only require a
# shell word boundary (_COMMAND_TAIL let `echo x > .env extra` / `echo x > .env # note` slip past).
# `#` is deliberately NOT a boundary: a glued `#` is part of the filename (`.env#backup`).
_WRITE_TARGET_BOUNDARY = r'(?=[\s;&|<>"\']|$)'

# ---- Hardline (unconditional) blocklist ---------------------------------------------------
# Commands that NEVER run via the agent, regardless of --yolo, approvals.mode=off, or cron approve
# mode — a floor below yolo. Applies only to environments that can damage the host (local, ssh,
# container-host cron); containerized backends already bypass the dangerous-command layer.
# Deliberately tiny: only things with no recovery path (root wipe, raw block device writes,
# shutdown, DoS). Recoverable operations (git reset --hard, chmod -R 777, curl|sh) stay in
# DANGEROUS_PATTERNS.

# Start-of-command position: start of string, newline, subshell opener ($( or backtick), optionally consuming
# sudo/env/exec/nohup/setsid/time wrappers. Keeps shutdown/reboot rules from firing on "echo reboot" / "grep
# 'shutdown' log". Real ;/&/| separators are converted to newlines by the quote-aware _mark_command_starts pass;
# keeping them here mistakes quoted data (grep '(safe|rm -rf /)') for commands.
# The verb is argv[1] for multi-call binaries; options before it are not applet selection (busybox --help reboot).
# A path-spelled verb (/sbin/reboot, ./rm, C:/.../shutdown.exe) is still that verb. A segment never crosses the `)`
# closing a substitution that _CMDPOS anchored inside: `ls $(pwd)/reboot` is data. Every run is possessive so a failed
# match never re-splits a whitespace / path / busybox run (cubic on blank-line runs; re.search holds the GIL), and only
# the last newline of a whitespace run starts a match (earlier ones reach the same word, rescanning once per newline).
# A segment holds no `=` / `<` / `>`: `HERMES_HOME=/tmp/x hermes` and `socat>/tmp/log` are not program paths.
_CMD_PATH = r'(?:/?+(?:[^\s/)=<>]++/)*+)?+'
_MULTI_CALL_PREFIX = r'(?:' + _CMD_PATH + r'(?:busybox|toybox)\b\s++)?+'

# Every run is possessive: a failed command-name match must not re-split a whitespace run between the
# leading and trailing \s (cubic on a long blank-line run, and re.search holds the GIL while it runs).
# Only the last newline of a whitespace run starts a match: an earlier one consumes the same run and
# reaches the same command word, so trying each would rescan the run once per newline.
_COMMAND_START = r'(?:^|\n(?![^\S\n]*+\n)|`|\$\()\s*+'
_COMMAND_PREFIX = (
    r'(?:sudo\s++(?:-[^\s]++\s++)*+)?' r'(?:env\s++(?:\w+=\S*+\s++)*+)?'  # optional sudo with flags, env VAR=VAL pairs
    r'(?:(?:exec|nohup|setsid|time)\s++)*+' r'\s*+'  # optional wrapper commands
    + _MULTI_CALL_PREFIX  # other wrappers (nice, timeout, command ...) are peeled by jaeger_authority.detectors.wrappers
    + _CMD_PATH
)
_CMDPOS = _COMMAND_START + _COMMAND_PREFIX

# The wrapper parser already leaves sudo listings intact. Don't peel them a second time
# in the power rules. Only consume unambiguous flags before -l: in `sudo -p -l reboot`
# the prompt is "-l". Keep the check local to this command start so later commands still match.
_SUDO_LIST = r'sudo[ \t]++(?:(?:-n++|--non-interactive)[ \t]++)*+(?:-n*+l[ln]*+|--list)(?=[ \t])'
_POWER_CMDPOS = _COMMAND_START + rf'(?!{_SUDO_LIST})' + _COMMAND_PREFIX

# Destructive-path matcher for the rm hardline rules: accept the path fully wrapped in a matching
# quote pair (`rm -rf "/"`, `rm -rf "$HOME"`) OR bare with a terminator (whitespace, end, or
# `) ` ; | &` so `$(rm -rf /)` is caught). A bare-token-only anchor lets quoted spellings slip past the floor.
# A quoted path must end its shell word too, past root-collapse components (`"C:/"./`, `"$HOME"/*`):
# `"$HOME"/build` and `"C:/"Users/me/build` name a subdirectory, not the protected root. The components
# may be quoted too (`"$HOME"'/'`, `"/"'./'"/"*`), but a quoted `*` is a literal name, not a glob.
# Every repeat is possessive: each piece ends at `/` or a quote, so the scan stays linear. Bare dots may
# also end at a quote whose segment starts the slash (`"/"..'/'` is `/../`), never one that adds dots (`...`).
_RM_COLLAPSE_SEG = r'(?:(?:\.\.?)?/)*+(?:\.\.?)?'
_RM_ROOT_COLLAPSE_TAIL = (rf'(?:(?:\.\.?)?/|\.\.?(?=["\']/)|"{_RM_COLLAPSE_SEG}"|\'{_RM_COLLAPSE_SEG}\')*+'
                          r'(?:\.\.?)?\**+(?=\s|$|[)`;|&])')


def _hardline_rm_path(path_alt: str, tail: str = r'(?:\s|$|[)`;|&])') -> str:
    return rf'(?:["\'](?:{path_alt})["\']{_RM_ROOT_COLLAPSE_TAIL}|(?:{path_alt}){tail})'


# Protected system roots whose recursive deletion has no recovery path.
# A trailing slash names the same dir (`/etc/`, dequoted `"/etc"/`); `.`/`..` before the glob climb (`/etc/../*` is `/*`).
_HARDLINE_SYSTEM_DIRS = r'(?:/home|/root|/etc|/usr|/var|/bin|/sbin|/boot|/lib)(?:/++(?:\.\.?+/++)*+\*?)?+'
# A quoted root glued to a system dir name is one shell word: `rm -rf "/"etc` deletes /etc, and so do
# `"/""etc"` / `"/"e"tc"` (quotes in the name are removed). One closing quote: the tail owns `""` pairs (a run was quadratic).
_QUOTED_ROOT_SYSTEM_DIR = (r'["\']/+["\']["\']*(?:' + '|'.join(r'["\']*'.join(name) for name in (
    'home', 'root', 'etc', 'usr', 'var', 'bin', 'sbin', 'boot', 'lib')) + r')["\']?' + _RM_ROOT_COLLAPSE_TAIL)

# `rm` plus flag group, shared by the rm hardline rules (plain concatenation, not f-string:
# backslashes in replacement fields are unsupported on the 3.11 floor). _CMDPOS-anchored so `rm`
# must be an actual command word (Git Bash's `rm.exe` too) — "rm -rf /" as DATA in `git commit -m "…rm -rf /…"` must not trip the floor.
_RM_FLAG_PREFIX = _CMDPOS + r'rm(?:\.exe)?\s+(-[^\s]*\s+)*'
# Vetoes the drive-root rules when THIS PowerShell delete carries a literal -Include that narrows it (`*.tmp`):
# not after cmd `/s` or GNU `--` (a file name there), not inside quotes/comments, not `*`/`*.*`/a list/`$x`,
# and never past a `)` that closes rm's own `$(...)`/subshell (`echo $(rm -rf C:/) -Include x` is echo's flag).
_PS_INCLUDE_NARROWS = r'(?!(?!(?:[^\r\n;&|]*\s)?(?:/s\b|--(?:\s|$)))(?:[^\r\n;&|#"\'`)]|"[^"\n]*"|\'[^\'\n]*\')*[^\S\r\n]-inc[a-z]*(?::|\s+)["\']?(?=[^\s,;&|"\'$`(){}@]*[^\s,;&|"\'$`(){}@*?.])[^\s,;&|"\'$`(){}@]+["\']?(?!\s*,)(?:[\s;&|)]|$))'
# Package-manager global options, each optionally taking ONE non-dash operand.
_PKG_OPTS = r'(?:-[^\s]+(?:\s+[^-\s][^\s]*)?\s+)*'

HARDLINE_PATTERNS = [
    # Root path: any root-anchored path whose components collapse to "/" in the shell ("/", "//",
    # "/.", "/./", "/../..", optional trailing glob). Each inter-slash segment must be exactly "."
    # or "..", so "/tmp", "/.ssh", even "/..." are literal dirs that fall through to the softer
    # DANGEROUS rules. The "/ \*" alt covers `rm -rf / *` (two args: "/" plus the glob).
    (_RM_FLAG_PREFIX + _hardline_rm_path(r'/(?:(?:\.\.?)?/)*(?:\.\.?)?\**|/ \*'), "recursive delete of root filesystem"),
    # Drive-letter root (`C:/`, `c:/*`; `C:\` reaches here as `C:/` via the Windows-path variant): same floor as "/".
    # A quoted bare `"C:"` counts only when the next quoted/bare segment starts the root slash (`"C:"'/'`).
    # PowerShell's `rm` alias with a literal narrowing `-Include` (`rm -r C:/* -Include *.tmp`) deletes only matches.
    # Caveat: Hermes runs the bare command through bash, where GNU rm rejects `-Include` unless POSIXLY_CORRECT is
    # set; then getopt stops at the root operand and `-Include` is a file name, so that delete only prompts.
    (_CMDPOS + r'rm\s+' + _PS_INCLUDE_NARROWS + r'(-[^\s]*\s+)*' + _hardline_rm_path(r'[a-z]:/(?:(?:\.\.?)?/)*(?:\.\.?)?\**|[a-z]:/ \*|[a-z]:(?=["\']["\']?/)'),
     "recursive delete of drive root"),
    (_RM_FLAG_PREFIX + '(?:' + _hardline_rm_path(_HARDLINE_SYSTEM_DIRS) + '|' + _QUOTED_ROOT_SYSTEM_DIR + ')',
     "recursive delete of system directory"),
    (_RM_FLAG_PREFIX + _hardline_rm_path(r'(?:~|\$\{?HOME\}?)(?:/?|/\*)?'), "recursive delete of home directory"),
    # Command-name rules (mkfs, dd, kill, shutdown...) are _CMDPOS-anchored so quoted prose
    # (`echo "does this use mkfs?"`) cannot trip the floor.
    # See #93392.
    (_CMDPOS + r'mkfs(\.[a-z0-9]+)?\b', "format filesystem (mkfs)"),
    # `dd` is a command-name token, so anchor it to command position like mkfs/rm/shutdown (#93392): quoted
    # prose such as `git commit -m "never dd of=/dev/sda"` is an argument, not a command. The argument tail
    # ([^\n]*of=/dev/...) is kept so flag order doesn't matter.
    (_CMDPOS + r'dd\b[^\n]*\bof=/dev/(sd|nvme|hd|mmcblk|vd|xvd)[a-z0-9]*', "dd to raw block device"),
    # Positionless rules (no command-name token: `>` sits mid-command, the fork bomb is a function
    # definition) are matched against a QUOTE-MASKED variant (_QUOTE_MASKED_HARDLINE_DESCRIPTIONS /
    # _mask_quoted_prose) so quoted prose cannot trip them; sh -c / bash -c / eval payloads still scan raw.
    # The redirect rule has no command-name token to anchor (`>` appears mid-command: `cat f > /dev/sda`),
    # so command-position anchoring is the wrong tool. It is instead matched against a QUOTE-MASKED variant
    # of the command (see _QUOTE_MASKED_HARDLINE / _mask_quoted_strings) so quoted prose (`echo "cat f >
    # /dev/sda"`) cannot trip it, while shell-carrying wrappers (sh -c / bash -c / eval) still surface their
    # payload as a raw detection variant — quoting is not a bypass (#93392).
    (r'>\s*/dev/(sd|nvme|hd|mmcblk|vd|xvd)[a-z0-9]*\b', "redirect to raw block device"),
    (r':\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:', "fork bomb"),
    # Kill every process on the system — anchor the command-name token so `echo "kill -1 sends SIGHUP to
    # everything"` doesn't trip (#93392).
    (_CMDPOS + r'kill\s+(-[^\s]+\s+)*-1\b', "kill all processes"),
    (_POWER_CMDPOS + r'(shutdown|reboot|halt|poweroff)\b(?!-|\.(?!exe\b))', "system shutdown/reboot"),
    (_POWER_CMDPOS + r'init\s+[06]\b', "init 0/6 (shutdown/reboot)"),
    (_POWER_CMDPOS + r'systemctl\s+(poweroff|reboot|halt|kexec)\b', "systemctl poweroff/reboot"),
    (_POWER_CMDPOS + r'telinit\s+[06]\b', "telinit 0/6 (shutdown/reboot)"),
    *windows_hardline_patterns(_CMDPOS),
]

# Pre-compiled at module load so the hot-path matcher never pays the cold re.compile fan-out
# (re._cache can be evicted by unrelated regex work).
_RE_FLAGS = re.IGNORECASE | re.DOTALL
# Positionless hardline rules matched against quote-masked variants (see above).
_QUOTE_MASKED_HARDLINE_DESCRIPTIONS = frozenset({"redirect to raw block device", "fork bomb"})
HARDLINE_PATTERNS_COMPILED = [
    (re.compile(p, _RE_FLAGS), d, d in _QUOTE_MASKED_HARDLINE_DESCRIPTIONS) for p, d in HARDLINE_PATTERNS
]
_WHATIF_STRICT = windows_whatif_strict_patterns(_CMDPOS)
_HARDLINE_PATTERNS_NO_WHATIF = [
    (re.compile(_WHATIF_STRICT[d], _RE_FLAGS), d, q) if d in _WHATIF_STRICT else (r, d, q)
    for r, d, q in HARDLINE_PATTERNS_COMPILED
]
# Commands that hand a quoted argument to another shell to EXECUTE: quoted text is code, not
# prose, so quote-masked hardline rules scan the raw string.
_SHELL_CARRIER_NAMES = frozenset({"eval", "sh", "bash", "zsh", "ksh", "dash", "source", "."})
# The shell members of _SHELL_CARRIER_NAMES, as one tuple plus alternation shared by every
# pipe/decode/process-substitution/heredoc pattern and the structural -c payload scan, so
# the shell-name list cannot drift between them again (the drift let `curl url | zsh` and
# `dash -c` through while bash/sh were flagged).
_SHELL_NAMES = ("bash", "sh", "zsh", "ksh", "dash")
_SHELL_NAMES_RE = "|".join(_SHELL_NAMES)
# Pipe-to-shell sink: the shell may sit behind launcher words (`sudo -u root -E`, `env -i A=1`,
# `/usr/bin/env`, `timeout 60`, `busybox`), be path-qualified (/bin/sh, ./zsh,
# C:\\msys64\\...\\bash.exe), quoted, .exe-suffixed, or followed by a redirect instead of
# whitespace. The lookahead terminator keeps `shred`, `shellcheck` and `bash-helper` out.
# fish/csh/tcsh read a script on stdin too, so they count here (they take no part in the -c
# payload scan). Launcher tokens fall in disjoint classes (a flag that takes a value -- sudo/env
# `-u USER`, `-g`, `-C` ... -- a bare flag, VAR=value, a duration) inside atomic/possessive
# groups, so each token has one parse and the scan stays linear; `sudo -u bash cat` reads `bash`
# as the user, not the shell.
_PIPE_SHELL_NAMES_RE = "|".join((*_SHELL_NAMES, "fish", "csh", "tcsh", "ash"))
_PIPE_SHELL_TOKEN_RE = (
    rf"['\"]?{_PIPE_PATH_PREFIX_RE}(?:{_PIPE_SHELL_NAMES_RE})(?:\.exe)?(?=['\"\s;&|<>)`]|$)"
)
# A stdin-reading interpreter with no script argument (or `-`) runs the piped text as code;
# `python3 -m json.tool` / `node script.js` name their own program and stay out. Output redirects
# (`> out.txt`, `2>&1`, `&>> log`) leave stdin alone; an input redirect replaces it and stays out.
_PIPE_OUTPUT_REDIRECT_RE = r"\s*+(?:[0-9]*+>>?|&>>?)\s*+(?:&[0-9-]|[^\s;&|<>()`]++)"
_PIPE_INTERPRETER_TOKEN_RE = (
    rf"{_PIPE_PATH_PREFIX_RE}(?:python[0-9.]*|node|perl|ruby|php)(?:\.exe)?(?:\s++-)?"
    rf"(?:{_PIPE_OUTPUT_REDIRECT_RE})*+(?=\s*+(?:[;&|)`}}]|$))"
)
# Lookup/list modes name a shell without running it (`command -v bash`, `sudo -l bash`). The `l`
# must be a bare flag: in `sudo -pl bash` / `-ul` it is the VALUE of -p / -u and bash runs.
_PIPE_LOOKUP_ONLY_RE = re.compile(
    rf"{_PIPE_PATH_PREFIX_RE}(?:command\s+-[a-zA-Z]*[vV]|sudo\s+(?:-(?-i:[^\W\dugUCDhpRrtT])*l|--list))\b",
    re.IGNORECASE,
)
# `| (bash)` / `| { bash; }`: a subshell or group opener in front of the sink still feeds it stdin.
_PIPE_SINK_RE = re.compile(
    rf"(?:\|&?\s*|>\(\s*)(?:[({{]\s*+)*+{_PIPE_WRAPPERS_RE}(?:{_PIPE_SHELL_TOKEN_RE}|{_PIPE_INTERPRETER_TOKEN_RE})",
    re.IGNORECASE,
)
_PIPE_FETCH_RE = re.compile(r"\b(?:curl|wget)\b", re.IGNORECASE)
_PIPE_OPERATOR_RE = re.compile(r"\|&?\s*|>\(\s*")
# The widened sink skips `||` (an or-list, not a pipe); main's raw sink keeps the old operator.
_PIPE_ONLY_OPERATOR_RE = re.compile(r"(?<!\|)\|(?!\|)&?\s*|>\(\s*")


# main's original sink (bare or slash-prefixed shell), scanned on the RAW text: a quoted payload handed
# to any carrier (su -c, ssh, xargs, docker exec ...) stays flagged exactly as before.
_PIPE_BARE_SINK_RE = re.compile(rf"\|\s*(?:[/\w]*/)?(?:{_SHELL_NAMES_RE})(?:\s|$|-c)", re.IGNORECASE)


_WMIC_SHADOW_DELETE_DESCRIPTION = "delete volume shadow copies (wmic)"
_DOWNLOAD_THEN_RUN_DESCRIPTION = "execute a just-downloaded file"
_SSH_REMOTE_POWER_DESCRIPTION = "shut down or reboot a remote host (ssh)"
class _PipeRemoteToShellMatcher:
    """Linear stand-in for the pipe-to-shell regex: find the first curl/wget, then try a sink only at
    each later `|` / `>(` (a leading `.*` rescanned the tail from every fetch word: quadratic).
    Two sinks: main's bare-shell sink on the raw text, so no case main caught is lost; and the widened
    launcher/path/quoted sink on quote-masked text, so prose that merely mentions a wrapped pipe stays
    quiet (raw again under an eval / sh -c carrier, whose quoted argument is code)."""

    def search(self, text: str):
        fetch = _PIPE_FETCH_RE.search(text)
        if fetch is None:
            return None
        if match := self._scan(text, fetch.end(), _PIPE_BARE_SINK_RE, _PIPE_OPERATOR_RE, lookup_guard=False):
            return match
        widened = text if _contains_shell_carrier(text) else _mask_quoted_prose(text)
        return self._scan(widened, fetch.end(), _PIPE_SINK_RE, _PIPE_ONLY_OPERATOR_RE, lookup_guard=True)

    @staticmethod
    def _scan(text: str, pos: int, sink: re.Pattern, operator: re.Pattern, lookup_guard: bool):
        while (op := operator.search(text, pos)) is not None:
            match = sink.match(text, op.start())
            if match and not (lookup_guard and _PIPE_LOOKUP_ONLY_RE.match(text, op.end())):
                return match
            pos = op.end()
        return None


_DEV_SOCKET_RE = re.compile(r"/dev/(?:tcp|udp)/", re.IGNORECASE)
# Redirect operators bash opens a /dev/tcp target for (`<<` is a heredoc delimiter, `>&N` a dup).
# No leading fd digits: search() only reads op.end(), and a `[0-9]*` prefix rescans a digit run from every offset.
_DEV_SOCKET_REDIRECT_OP_RE = re.compile(r"&>>?|<>|>>|>&|<&|>\||(?<!<)<(?!<)|>")


class _DevSocketRedirectMatcher:
    """`... > /dev/tcp/h/p` reverse shells. The operator is found on the quote-masked text, so prose that
    quotes a redirect stays quiet; the operand is then read and dequoted from the real text, so a quoted
    target (`> "/dev/tcp/h/1"`, `3<>'/dev/udp/h/53'`, `> /dev/"tcp"/h/1`) still counts."""

    def search(self, text: str):
        from .shell_deobfuscation import _deobfuscate_shell_word_for_detection, _read_shell_word
        # No literal "/dev/" prefilter: the operand is dequoted below, so `> /"dev"/tcp/h/1` must reach it.
        for op in _DEV_SOCKET_REDIRECT_OP_RE.finditer(_mask_quoted_prose(text)):
            _, _, word = _read_shell_word(text, op.end())
            if _DEV_SOCKET_RE.match(_deobfuscate_shell_word_for_detection(word)):
                return op
        return None




def _contains_shell_carrier(command: str) -> bool:
    """Return whether any command-position word is a shell-carrying command."""
    from .shell_deobfuscation import _deobfuscate_shell_word_for_detection, _iter_shell_command_word_spans
    return any(
        os.path.basename(_deobfuscate_shell_word_for_detection(word)).lower() in _SHELL_CARRIER_NAMES
        for _, _, word in _iter_shell_command_word_spans(command)
    )

def _mask_quoted_prose(command: str) -> str:
    """Blank out quoted string CONTENT for positionless hardline matching (detection-only).
    Quote characters stay; inside double quotes `$(...)` and backtick spans are kept RAW because
    the shell really executes them. An unclosed quote masks to end-of-string, which cannot hide a
    runnable command (the shell would not run it either).

    Detection-only rewrite used by the quote-masked hardline rules (redirect-to-block-device, fork bomb):
    text inside single or double quotes is data the shell passes as an argument, so `echo "cat f >
    /dev/sda"` must not trip the unconditional floor (#93392). Unquoted text is untouched.
    """
    return "".join(
        command[i:j] if quote is None or kind in ("quote", "subst") else " " * (j - i)
        for kind, i, j, quote in _scan_shell(command, subst="q", naive_backtick=True)
    )
