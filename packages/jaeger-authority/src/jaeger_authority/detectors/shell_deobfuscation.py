"""Shell command normalization, tokenization, exec-flag inspection, and deobfuscation."""

from __future__ import annotations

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

from .hardline_catalog import (
    HARDLINE_PATTERNS,
    HARDLINE_PATTERNS_COMPILED,
    _ANSI_ESCAPE_RE,
    _CMDPOS,
    _CMD_PATH,
    _COMMAND_PREFIX,
    _COMMAND_START,
    _COMMAND_TAIL,
    _CREDENTIAL_FILES,
    _CREDENTIAL_UPLOAD_DESCRIPTION,
    _DEV_SOCKET_RE,
    _DEV_SOCKET_REDIRECT_OP_RE,
    _DOWNLOAD_THEN_RUN_DESCRIPTION,
    _DevSocketRedirectMatcher,
    _GLOBAL_FLAGS,
    _HARDLINE_PATTERNS_NO_WHATIF,
    _HARDLINE_SYSTEM_DIRS,
    _HERMES_CONFIG_PATH,
    _HERMES_ENV_PATH,
    _HERMES_HOME_DIR,
    _HOME_PREFIX,
    _HOME_SENSITIVE_CREATE_TARGET,
    _HOME_SENSITIVE_WRITE_TARGET,
    _INVISIBLE_UNICODE_DESCRIPTION,
    _MACOS_PRIVATE_SYSTEM_PATH,
    _MULTI_CALL_PREFIX,
    _PIPE_BARE_SINK_RE,
    _PIPE_FETCH_RE,
    _PIPE_INTERPRETER_TOKEN_RE,
    _PIPE_LOOKUP_ONLY_RE,
    _PIPE_ONLY_OPERATOR_RE,
    _PIPE_OPERATOR_RE,
    _PIPE_OUTPUT_REDIRECT_RE,
    _PIPE_SHELL_NAMES_RE,
    _PIPE_SHELL_TOKEN_RE,
    _PIPE_SINK_RE,
    _PKG_OPTS,
    _POWER_CMDPOS,
    _PROJECT_CONFIG_PATH,
    _PROJECT_ENV_PATH,
    _PROJECT_SENSITIVE_WRITE_TARGET,
    _PS_INCLUDE_NARROWS,
    _PipeRemoteToShellMatcher,
    _QUOTED_ROOT_SYSTEM_DIR,
    _QUOTE_MASKED_HARDLINE_DESCRIPTIONS,
    _RE_FLAGS,
    _RM_COLLAPSE_SEG,
    _RM_FLAG_PREFIX,
    _RM_ROOT_COLLAPSE_TAIL,
    _SECRET_FILE,
    _SECRET_VAR,
    _SENSITIVE_WRITE_TARGET,
    _SHELL_CARRIER_NAMES,
    _SHELL_NAMES,
    _SHELL_NAMES_RE,
    _SHELL_RC_FILES,
    _SSH_REMOTE_POWER_DESCRIPTION,
    _SSH_SENSITIVE_PATH,
    _SUDO_LIST,
    _SYSTEM_CONFIG_PATH,
    _UPLOAD_FLAG,
    _USER_SENSITIVE_WRITE_TARGET,
    _WHATIF_STRICT,
    _WMIC_SHADOW_DELETE_DESCRIPTION,
    _WRITE_TARGET_BOUNDARY,
    _hardline_rm_path,
    _strip_ansi_escapes,
)



# ---- Detection ----------------------------------------------------------------------------
def _normalize_command_for_detection(command: str) -> str:
    """Normalize a command before pattern matching so ANSI escapes, null bytes, Unicode fullwidth
    forms, and shell splicing tricks cannot bypass detection."""
    strip_ansi = _strip_ansi_escapes
    # Decode $'...' first: the escape strip below would turn $'\x72\x6d' into $'x72x6d', and the
    # home fold must see the decoded absolute path.
    command = expand_ansi_c_quotes(command)
    command = unicodedata.normalize('NFKC', strip_ansi(command).replace('\x00', ''))
    # Collapse backslash-newline continuations (`rm -rf \<newline>/` runs as `rm -rf /`). MUST
    # precede the generic escape strip below, whose [^\n] class skips newlines and would leave the
    # backslash wedged between tokens, defeating the structured rm/mkfs/dd patterns incl. the HARDLINE floor.
    command = re.sub(r'\\\r?\n', '', command)
    # Fold absolute user/Hermes home prefixes to ~/ and ~/.hermes/ so the static patterns catch /home/alice/.bashrc
    # and C:\Users\example\.bashrc. Resolved at detection time (not import time) so it tracks HOME/HERMES_HOME set
    # later. MUST run before the backslash strip (which would dissolve C:\Users\example to C:Usersalice). Hermes home
    # first: on Windows it nests under the user home, and folding the user home first would eat the prefix it needs.
    command = _rewrite_resolved_hermes_home(command)
    command = _rewrite_resolved_user_home(command)
    # Strip backslash-escapes (r\m -> rm) and empty-string literals (r''m -> rm).
    command = re.sub(r'\\([^\n])', r'\1', command)
    command = re.sub(r"''|\"\"", '', command)
    # Collapse $IFS / ${IFS...} (incl. `${IFS:0:1}`) to a space: IFS defaults to whitespace, so `rm${IFS}-rf${IFS}/`
    # runs as `rm -rf /`, and every pattern — incl. the hardline floor — anchors on literal \s between tokens.
    return re.sub(r'\$\{IFS\b[^}]*\}|\$IFS\b', ' ', command)


def _lower_preserving_flags(command: str) -> str:
    """Lowercase a detection variant for the pattern pass while keeping dash-prefixed tokens
    byte-for-byte, so case-dependent flags keep their distinction. All dangerous patterns are
    compiled case-insensitively, so preserved flag case is invisible to them except where a
    pattern explicitly scopes a case-sensitive group. Non-flag tokens (command words, quoted
    prose, paths) are lowercased exactly as before; separators and whitespace are untouched."""
    return ''.join(t if t.startswith('-') else t.lower() for t in re.split(r'(\s+)', command))


_PARAM_REPLACEMENT_RE = re.compile(r"\$\{[^}/\s]+/[^}/]*/(?P<replacement>[^}]*)\}")
_PARAM_DEFAULT_RE = re.compile(r"\$\{[^}:}\s]+:-(?P<default>[^}]*)\}")
_SIMPLE_SHELL_LITERAL_RE = re.compile(r"^[A-Za-z0-9_./:@%+=,-]+$")
_ENV_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_COMMAND_WRAPPER_WORDS = {"sudo", "env", "exec", "nohup", "setsid", "time", "command", "builtin",
                          "nice", "timeout", "stdbuf", "ionice", "chrt", "taskset", "chroot"}
_SUDO_OPTIONS_WITH_ARG = {"-c", "--close-from", "-g", "--group", "-h", "--host", "-p", "--prompt", "-u", "--user"}
# Adapted from embwl0x's command-position work in #76063. Option operands are
# data, not executable positions; option spelling remains case-sensitive.
_COMMAND_WRAPPER_OPTIONS_WITH_ARG = {
    "chroot": {"--groups", "--userspec"},
    "sudo": _SUDO_OPTIONS_WITH_ARG,
    "env": {"-a", "--argv0", "-C", "--chdir", "-S", "--split-string", "-u", "--unset"},
    "exec": {"-a"}, "nice": {"-n", "--adjustment"},
    "time": {"-f", "--format", "-o", "--output"},
    "timeout": {"-k", "--kill-after", "-s", "--signal"},
    "stdbuf": {"-e", "--error", "-i", "--input", "-o", "--output"},
    "ionice": {"-c", "--class", "-n", "--classdata"},
}
_COMMAND_WRAPPER_NON_EXECUTING_OPTIONS = {
    "command": {"-v", "-V"}, "chrt": {"-p", "--pid"},
    "ionice": {"-p", "--pid", "--pgid", "--uid"}, "taskset": {"-p", "--pid"},
    # sudo's list / validate / remove-timestamp modes take no command (`sudo -k cmd` does run it).
    "sudo": {"-l", "--list", "-v", "--validate", "-K", "--remove-timestamp"},
}

_COMMAND_WRAPPER_POSITIONAL_ARGS = {"chroot": 1, "chrt": 1, "taskset": 1, "timeout": 1}
_SHELL_COMMAND_TRANSITIONS = {"if", "then", "else", "elif", "do", "while", "until", "!", "coproc"}
_SHELL_REDIRECTION_RE = re.compile(r"(?:[0-9]+)?(?:>>|<<|<>|>&|<&|>\||[<>])")

_INTERPRETER_NAME_RES = tuple((family, re.compile(pattern)) for family, pattern in (
    ("python", r"py(?:\.exe)?|python[23]?(?:\.\d+)*(?:\.exe)?"), ("node", r"node(?:js)?(?:\.exe)?"),
    ("perl", r"perl[0-9]*(?:\.\d+)*(?:\.exe)?"), ("ruby", r"ruby[0-9.]*(?:\.exe)?"), ("php", r"php(?:\.exe)?"),
    ("powershell", r"powershell(?:\.exe)?|pwsh(?:\.exe)?"),
    ("bun", r"bun(?:\.exe)?"), ("deno", r"deno(?:\.exe)?"),
))
_INTERPRETER_EXEC_FLAGS = {
    "python": {"-c"}, "node": {"-e", "--eval", "-p", "--print"}, "perl": {"-e", "--eval"}, "ruby": {"-e"},
    "php": {"-r"}, "powershell": {"-command", "-c", "-file", "-f"},
    "bun": {"-e", "--eval"}, "deno": {"eval", "-e", "--eval"},
}
_INTERPRETER_WITH_ARG = {
    "python": {"-W", "-X", "--check-hash-based-pycs"},
    "node": {"-C", "--conditions", "--cpu-prof-dir", "--diagnostic-dir", "--icu-data-dir", "--import", "--loader",
             "--openssl-config", "--require", "--title"},
    "perl": {"-0", "-F", "-I", "-M", "-m", "-x"}, "ruby": {"-C", "-E", "-F", "-I", "-K", "-r"},
    "php": {"-c", "-d", "-z"},
    "powershell": {"-configurationname", "-custompipename", "-executionpolicy", "-inputformat", "-outputformat",
                   "-settingsfile", "-version", "-windowstyle", "-workingdirectory"},
    # Deno's inline-script entry is the bare `eval` subcommand; the only global option that
    # may precede it and take a separate value is `-L/--log-level <level>` (`--env-file[=v]`
    # binds with `=`; the `--unstable-*` and `--ext` flags belong after `eval`).
    "bun": {"--config", "--cwd", "--env-file", "--preload", "--require"}, "deno": {"-L", "--log-level"},
}
_READ_TOOL_EXEC_FLAGS = {
    "sort": {"--compress-program"}, "rg": {"--pre", "--hostname-bin"}, "ag": {"--pager"},
    "man": {"--pager", "--html", "-P", "-H"},
}
# Required-argument options are ownership boundaries: an option-looking next token is data, not another option. These
# sets mirror the invocation grammar of the supported binaries (ripgrep 14, GNU sort, man-db, and ag 2.2).
_READ_TOOL_LONG_OPTIONS_WITH_ARG = {
    "rg": {
        "--after-context", "--before-context", "--color", "--colors", "--context", "--context-separator",
        "--dfa-size-limit", "--encoding", "--engine", "--field-context-separator", "--field-match-separator",
        "--file", "--generate", "--glob", "--hostname-bin", "--hyperlink-format", "--iglob", "--ignore-file",
        "--max-columns", "--max-count", "--max-depth", "--max-filesize", "--path-separator", "--pre", "--pre-glob",
        "--regex-size-limit", "--regexp", "--replace", "--sort", "--sortr", "--threads", "--type", "--type-add",
        "--type-clear", "--type-not",
    },
    "sort": {
        "--batch-size", "--buffer-size", "--compress-program", "--field-separator", "--files0-from", "--key",
        "--output", "--parallel", "--random-source", "--sort", "--temporary-directory",
    },
    "man": {
        "--config-file", "--encoding", "--extension", "--locale", "--manpath", "--pager", "--preprocessor",
        "--prompt", "--recode", "--sections", "--systems",
    },
    "ag": {
        "--ackmate-dir-filter", "--color-line-number", "--color-match", "--color-path", "--depth",
        "--filename-pattern", "--file-search-regex", "--ignore", "--ignore-dir", "--max-count", "--pager",
        "--path-to-ignore", "--width", "--workers",
    },
}
_READ_TOOL_SHORT_OPTIONS_WITH_ARG = {
    "rg": frozenset("efEmjgdtTABCMr"), "sort": frozenset("koStT"), "man": frozenset("CRLmMSserEPp"),
    "ag": frozenset("gGmpW"),
}
_GREP_OPTIONS_WITH_ARG = {
    "--after-context", "--before-context", "--binary-files", "--context", "--directories", "--devices", "--exclude",
    "--exclude-dir", "--exclude-from", "--include", "--label", "--max-count", "--regexp", "--file",
}
_GREP_SHORT_OPTIONS_WITH_ARG = {"A", "B", "C", "D", "d", "e", "f", "m"}
_BASH_OPTIONS_WITH_ARG = {"-O", "+O", "-o", "+o", "--init-file", "--rcfile"}
_BASH_SHORT_OPTION_LETTERS = frozenset("ilrsDcabefhkmnptuvxBCEHPTOo")
_MAX_DETECTION_COMMAND_CHARS, _MAX_SEPARATOR_FREE_COMMAND_CHARS, _MAX_DETECTION_SEGMENTS = 128_000, 4_096, 25_000
_MAX_SUBSTITUTION_DEPTH = 32
# A backslash-newline that an even run of backslashes precedes (so the backslash is not itself escaped).
_LINE_CONTINUATION_RE = re.compile(r"(?<!\\)((?:\\\\)*+)\\\r?\n")
_PARSER_LIMIT_DESCRIPTION = "command parser limit exceeded"
# Each nested eval re-parses the rest of the command, so every level is a full rescan.
_MAX_EVAL_NESTING = 8
_MALFORMED_EXEC_DESCRIPTION = "command parser limit or malformed executable payload"
# A scan that ran out of its step budget: approval, never remembered (a session or always grant
# would wave every later unscanned command through), and not a hardline refusal.
_SCAN_INCOMPLETE_DESCRIPTION = "command too complex to scan fully; review before running"
# A refusal from the budget-trip fallback, which also reads quoted text as code: say so, so the block
# message can point at splitting the command instead of claiming the operation was seen.
_FALLBACK_MATCH_SUFFIX = " (a quick re-read of a command too complex to scan fully; quoted text can match)"
_GATEWAY_LIFECYCLE_SPLICE_DESCRIPTION = "stop/restart hermes gateway via shell-spliced verb (kills running agents)"


def _command_parser_limit_exceeded(command: str) -> bool:
    """Bound all parser work before normalization/tokenization. Separator counting is deliberately
    conservative: quoted separators over-count, but crossing the ceiling fails closed rather than
    letting an uninspected suffix execute."""
    if len(command) > _MAX_DETECTION_COMMAND_CHARS:
        return True
    # Long separator-free input has no compound-command utility and makes every regex inspect one giant token.
    if len(command) > _MAX_SEPARATOR_FREE_COMMAND_CHARS and not any(char in command for char in ";&|\n"):
        return True
    # Every nested `$(` level adds a command word whose literal-substitution pass rescans the rest of
    # the nesting, so detection cost grows ~cubically with depth (306 chars at depth 100 took ~4 s,
    # depth 240 ~50 s). No real command nests this deep; crossing the ceiling fails closed. Measured
    # on the author's quoting after NFKC (fullwidth `$（` folds to `$(`), with and without line
    # continuations (`$\<newline>(` is `$(` to bash, but not in a quoted heredoc body); comments and
    # quoted-heredoc bodies are data. Nesting that only the escape strip mints (`\$\(`, `\")\"`) is
    # not nesting in bash: the scan budget bounds it, and a trip asks for approval (`$''(` nests
    # too, but its scan stays linear).
    folded = unicodedata.normalize("NFKC", command)
    if max(_parser_budget.substitution_depth(text) for text in {folded, _LINE_CONTINUATION_RE.sub(r"\1", folded)}) \
            > _MAX_SUBSTITUTION_DEPTH:
        return True
    return sum(command.count(char) for char in ";&|\n") >= _MAX_DETECTION_SEGMENTS


def _splice(command: str, edits) -> str:
    """Apply sorted, non-overlapping ``(start, end, text)`` edits to *command* in one pass
    (re-slicing per edit is quadratic on 10k+ segments)."""
    parts, previous = [], 0
    for start, end, text in edits:
        parts.extend((command[previous:start], text))
        previous = end
    return "".join(parts) + command[previous:]


def _interpreter_family(executable: str) -> str | None:
    name = os.path.basename(executable).lower()
    return next((family for family, name_re in _INTERPRETER_NAME_RES if name_re.fullmatch(name)), None)


def _shell_segment_tokens(segment: str, start: int) -> list[str] | None:
    """Tokenize an already-bounded command segment. ``None`` distinguishes malformed quoting from
    an empty segment so callers can fail closed for a program-bearing option rather than silently
    skip it."""
    try:
        lexer = shlex.shlex(segment[start:], posix=True, punctuation_chars="<>")
        lexer.whitespace_split, lexer.commenters = True, ""
        return list(lexer)
    except ValueError:  # health: allow JH001 -- fail-closed shell parser/detector fallback on malformed input
        return None


def _iter_top_level_shell_segments(command: str):
    """Yield top-level command segments in one left-to-right pass."""
    start = 0
    for kind, i, j, quote in _scan_shell(command, comments=True):
        if kind == "comment" or (kind == "char" and quote is None and command[i] in ";&|\n"):
            if start < i:
                yield command[start:i]
            start = j
    if start < len(command):
        yield command[start:]


def _interpreter_exec_flag(family: str, args: list[str]) -> str | None:
    """Return an execution-bearing interpreter option, if present."""
    flags, with_arg = _INTERPRETER_EXEC_FLAGS[family], _INTERPRETER_WITH_ARG[family]
    powershell = family == "powershell"
    skip_value = False
    for token in args:
        if skip_value:
            skip_value = False
            continue
        if token == "--" or (not powershell and not token.startswith("-")):
            # Deno evaluates inline scripts via a bare `eval` subcommand rather than a dash
            # flag: the FIRST positional token, after any global options (`deno -q eval ...`);
            # a later positional `eval` (`deno run eval.ts`) stays data.
            if family == "deno" and token.lower() == "eval":
                return "eval"
            break
        option, equals, _ = token.partition("=")
        comparable = option.lower() if powershell else option
        if comparable in flags:
            return comparable
        # `-Wonce` and `ruby -rjson` attach an option value; they are not short-option bundles containing an execution
        # flag. PowerShell's normal long options also use one dash, so bundle parsing never applies to that family.
        has_attached_option_value = any(
            option.startswith(short) and len(option) > len(short)
            for short in with_arg if short.startswith("-") and not short.startswith("--")
        )
        if not powershell and not option.startswith("--") and len(option) > 2 and not has_attached_option_value:
            bundled = next((f"-{char}" for char in option[1:] if f"-{char}" in flags), None)
            if bundled:
                return bundled
        skip_value = comparable in with_arg and not equals
    return None


def _bash_exec_payload(args: list[str]) -> tuple[bool, str | None]:
    """Return whether Bash ``-c`` occurs and the command string it owns.

    ``-c`` is an invocation flag, not an option that immediately consumes the
    next word. Shells keep parsing invocation options after it: in
    ``sh -c -x cmd`` and ``bash -c -o nounset cmd``, ``cmd`` is the command
    string. Parse the complete option prefix, including option operands and
    ``--``, before selecting the first non-option word as the payload.
    """
    index = 0
    found_c = False
    while index < len(args):
        token = args[index]
        if token == "--":
            index += 1
            break
        if not token.startswith(("-", "+")):
            break
        if token in _BASH_OPTIONS_WITH_ARG:
            index += 2
            continue
        if token.startswith("--"):
            index += 1
            continue
        chars = token[1:]
        # Bash option letters are case-sensitive. Restricting this to its
        # documented alphabet preserves invalid controls such as `-Wc`.
        if not set(chars) <= _BASH_SHORT_OPTION_LETTERS:
            index += 1
            continue
        found_c = found_c or "c" in chars  # `+c` is the command-string flag too
        consumed_option_arg = "O" in chars or "o" in chars
        index += 1 + int(consumed_option_arg)
    payload = args[index] if found_c and index < len(args) else None
    return found_c, payload


def _read_tool_exec_flag(tool: str, args: list[str]) -> tuple[str, str] | None:
    """Return (option, program) for a read-only tool's program-running flag."""
    flags = _READ_TOOL_EXEC_FLAGS[tool]
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            break
        option, equals, payload = token.partition("=")
        payload = payload if equals else None
        matched = option if option in flags else None
        if tool == "man" and token.startswith(("-P", "-H")) and len(token) > 2:
            matched, payload = token[:2], token[2:]
        if matched:
            if payload is None and index + 1 < len(args):
                payload = args[index + 1]
            # The option owns its program argument regardless of spelling; the real binaries
            # execute a '-'-prefixed payload rather than reparsing it.
            if payload:
                return matched, payload
            index += 2 if payload is not None and "=" not in token else 1
        elif option in _READ_TOOL_LONG_OPTIONS_WITH_ARG[tool] and payload is None:
            index += 2
        elif token.startswith("-") and not token.startswith("--") and len(token) > 1:
            # In a short bundle, the first argument-taking option owns the rest of the token, or
            # the following token when it occurs last.
            shorts = _READ_TOOL_SHORT_OPTIONS_WITH_ARG[tool]
            owner = next((k for k, char in enumerate(token[1:], start=1) if char in shorts), None)
            index += 2 if owner == len(token) - 1 else 1
        else:
            index += 1
    return None


def _powershell_command_payload(args: list[str]) -> str | None:
    """The script text ``-Command``/``-c`` runs (every remaining argument, joined as PowerShell does),
    so commands after its first one reach the command-position rules. ``-File`` runs a path."""
    skip_value = False
    for index, token in enumerate(args):
        if skip_value:
            skip_value = False
            continue
        option = token.lower()
        if option in ("-command", "-c"):
            return " ".join(args[index + 1:]) or None
        if option in ("-file", "-f") or not option.startswith("-"):
            return None
        skip_value = option in _INTERPRETER_WITH_ARG["powershell"]
    return None


def _execution_flag_findings(command: str):
    """Yield scoped execution mechanisms and any executable payloads."""
    for segment in _iter_top_level_shell_segments(command):
        for start, _, word in _iter_shell_command_word_spans(segment):
            executable = _deobfuscate_shell_word_for_detection(word)
            tokens = _shell_segment_tokens(segment, start)
            executable_name = os.path.basename(executable).lower()
            family = _interpreter_family(executable)
            if tokens is None:
                if family is not None or executable_name in _READ_TOOL_EXEC_FLAGS:
                    yield (_MALFORMED_EXEC_DESCRIPTION, None)
                continue
            if not tokens:
                continue
            args = tokens[1:]
            if family and _interpreter_exec_flag(family, args):
                yield ("script execution via -e/-c flag",
                       _powershell_command_payload(args) if family == "powershell" else None)
            elif family and any(token.startswith("<<") for token in args):
                yield ("script execution via heredoc", None)
            else:
                if executable_name in _SHELL_NAMES:
                    found, payload = _bash_exec_payload(args)
                    if found:
                        yield ("shell command via -c/-lc flag", payload)
                if executable_name in _READ_TOOL_EXEC_FLAGS:
                    finding = _read_tool_exec_flag(executable_name, args)
                    if finding:
                        yield (f"arbitrary program execution via {executable_name} {finding[0]}", finding[1])


def _eval_payload(args: list[str]) -> str | None:
    """Return the shell code eval would run: its arguments joined by spaces."""
    # eval takes no options: only an explicit ``--`` is consumed. A first word such
    # as ``-x`` is code (zsh reports it missing and runs the rest of the list).
    if args and args[0] == "--":
        args = args[1:]
    return " ".join(args) or None


def _eval_payloads(command: str):
    """Yield the code each ``eval`` in *command* hands back to the shell, like a ``-c`` payload.
    Kept out of _execution_flag_findings: eval is not itself a dangerous mechanism, only its code is."""
    for segment in _iter_top_level_shell_segments(command):
        for start, _, word in _iter_shell_command_word_spans(segment):
            if os.path.basename(_deobfuscate_shell_word_for_detection(word)).lower() != "eval":
                continue
            # Bound to eval's own command: a `$(eval …)` / backtick nested in an outer command ends at
            # its closing `)`/`` ` ``, so the outer command's arguments are not eval code.
            tokens = _shell_segment_tokens(_shell_command_segment(segment, start), 0)
            payload = _eval_payload(tokens[1:]) if tokens else None
            if payload:
                yield payload


def _nested_payloads(source: str, eval_depth: int, capped: list[str] | None):
    """Yield ``(payload, eval_depth)`` for each program-bearing option and eval in *source*. eval code is
    one level deeper; past _MAX_EVAL_NESTING it is not surfaced (`eval eval … ls` made detection
    quadratic) and *source* is recorded in *capped* so the caller can fail closed."""
    for _, payload in _execution_flag_findings(source):
        if payload:
            yield payload, eval_depth
    if eval_depth < _MAX_EVAL_NESTING:
        for payload in _eval_payloads(source):
            yield payload, eval_depth + 1
    elif capped is not None and next(_eval_payloads(source), None):
        capped.append(source)


def _skip_shell_whitespace(command: str, pos: int) -> int:
    while pos < len(command) and command[pos].isspace():
        pos += 1
    return pos


def _read_shell_word(command: str, pos: int) -> tuple[int, int, str]:
    """Read one shell word without executing expansions."""
    start = end = _skip_shell_whitespace(command, pos)
    for kind, i, j, quote in _scan_shell(command, start, subst="u", brace=True):
        if kind == "char" and quote is None and (command[i].isspace() or command[i] in ";&|<>()"):
            break
        end = j
    return (start, end, command[start:end])


def _literal_command_substitution_output(script: str) -> str | None:
    """Resolve tiny literal command substitutions without executing a shell."""
    _parser_budget.charge(len(script))
    try:
        tokens = shlex.split(script, posix=True)
    except ValueError:
        tokens = []
    if not tokens:
        return None
    command, args = tokens[0].lower(), tokens[1:]
    if command == "echo":
        while args and re.fullmatch(r"-[nEe]+", args[0]):
            args = args[1:]
    elif command != "printf":
        return None
    if len(args) == 1 and _SIMPLE_SHELL_LITERAL_RE.fullmatch(args[0]):
        return args[0]
    if command == "printf" and len(args) == 2 and args[0] == "%s" and _SIMPLE_SHELL_LITERAL_RE.fullmatch(args[1]):
        return args[1]
    return None


def _replace_simple_command_substitutions(word: str) -> str:
    chars: list[str] = []
    i = 0
    while i < len(word):
        opener = 2 if word.startswith("$(", i) else 1 if word[i] == "`" else 0
        end = (_scan_dollar_paren_end if opener == 2 else _scan_backtick_end)(word, i) if opener else None
        replacement = _literal_command_substitution_output(word[i + opener:end - 1]) if end is not None else None
        if replacement is None or end is None:
            replacement, end = word[i], i + 1
        chars.append(replacement)
        i = end
    return "".join(chars)


def _replace_simple_shell_expansions(word: str) -> str:
    word = _replace_simple_command_substitutions(word)
    word = _PARAM_REPLACEMENT_RE.sub(lambda match: match.group("replacement"), word)
    return _PARAM_DEFAULT_RE.sub(lambda match: match.group("default"), word)


def _strip_shell_word_syntax(word: str) -> str:
    return "".join(
        word[i + 1] if kind == "esc" else word[i]
        for kind, i, _, _ in _scan_shell(word) if kind != "quote"
    )


# A brace word in COMMAND position expands to its comma-separated alternatives as separate words:
# `{rm,-rf,/}` runs as `rm -rf /`. Argument-position braces (`find / -{delete,print}`) never reach
# this deobfuscator, so the dynamic-word rules keyed on them still fire. No quotes/$/nesting.
_BRACE_ALTERNATION_RE = re.compile(r"\{([A-Za-z0-9_./:%@+=^-]+(?:,[A-Za-z0-9_./:%@+=^-]+)+)\}")


def _deobfuscate_shell_word_for_detection(word: str) -> str:
    """Approximate how shell syntax can spell a command word: collapses quoting/escaping plus
    simple literal command substitutions in the word itself. Intentionally narrow and non-executing."""
    # Pure, and the word walkers ask for the same words once per command start: memoize per call.
    return _parser_budget.memo(_deobfuscate_shell_word, word)


def _deobfuscate_shell_word(word: str) -> str:
    if brace := _BRACE_ALTERNATION_RE.fullmatch(word):
        return brace.group(1).replace(",", " ")
    for _ in range(2):
        previous = word
        word = _strip_shell_word_syntax(_replace_simple_shell_expansions(word))
        if word == previous:
            break
    return word


def _iter_shell_command_starts(command: str):
    starts = [0]

    def scan(start: int, end: int) -> None:
        skip = -1
        for kind, i, j, quote in _scan_shell(command, start, end, subst="uq", stop_unterminated=True,
                                            comments=True):
            if kind == "subst":
                # Record a nested $(...)/backtick command start and scan its body.
                inner = i + (1 if command[i] == "`" else 2)
                starts.append(inner)
                scan(inner, end if j is None else j - 1)
            elif kind == "char" and quote is None and i != skip:
                # `{` opens a brace group only as its own word (after whitespace or a separator): `${IFS}`
                # is a parameter expansion and `-{delete,print}` a brace-expansion word, and a start
                # marked inside either splits the word the flat patterns need to see intact.
                if command[i] in "(;\n" or (command[i] == "{" and (i == 0 or command[i - 1].isspace()
                                                                   or command[i - 1] in "(;&|)")):
                    starts.append(i + 1)
                elif command[i] in "&|":
                    repeated = i + 1 < end and command[i + 1] == command[i]
                    skip = i + 1 if repeated else skip
                    starts.append(i + 1 + repeated)

    scan(0, len(command))
    seen = set()
    run_from = run_to = -1
    for start in starts:
        # Each newline of a blank-line run is a start that skips to the same word: reuse the last skip
        # when the start falls inside the run it covered instead of rescanning the run per newline.
        if not run_from <= start <= run_to:
            run_from, run_to = start, _skip_shell_whitespace(command, start)
        start = run_to
        if start >= len(command) or start in seen or _is_shell_comment_start(command, start):
            continue
        seen.add(start)
        yield start
        _, end, word = _read_shell_word(command, start)
        if word in _SHELL_COMMAND_TRANSITIONS:
            starts.append(end)


def _mark_command_starts(command: str, marker: str = "\n", skip=()) -> str:
    """Insert *marker* (a newline) before each real (quote-aware) command start.
    ``\\n`` is already a ``_CMDPOS`` separator, so this exposes subshell ``(cmd)`` and brace-group
    ``{ cmd; }`` openers — which the flat pattern class omits — to the anchored patterns WITHOUT the
    quoted-prose false positives that adding ``(`` / ``{`` to ``_CMDPOS`` would cause: starts inside
    quotes are never produced, so ``--title "block (reboot)"`` is left as-is."""
    skip_starts = [a for a, _ in skip]  # sorted, non-overlapping spans
    offsets = sorted(o for o in _iter_shell_command_starts(command) if o > 0 and not (
        (k := bisect.bisect_right(skip_starts, o) - 1) >= 0 and o < skip[k][1]))
    return _splice(command, [(o, o, marker) for o in offsets]) if offsets else command


def _iter_shell_command_word_spans(command: str):
    """Yield command-position words that may be executable names."""
    from .wrappers import _is_query_option
    for pos in _iter_shell_command_starts(command):
        wrapper, positionals = None, 0
        options, skip_arg = True, False
        while pos < len(command):
            redirect = _SHELL_REDIRECTION_RE.match(command, _skip_shell_whitespace(command, pos))
            if redirect:
                _, pos, _ = _read_shell_word(command, redirect.end())
                continue
            word_start, word_end, word = _read_shell_word(command, pos)
            if word_start == word_end:
                break
            pos = word_end
            deobfuscated = _deobfuscate_shell_word_for_detection(word)
            name = os.path.basename(deobfuscated).lower()
            if skip_arg:
                skip_arg = False
                continue
            if wrapper and options and deobfuscated == "--":
                options = False
                continue
            if wrapper and options and deobfuscated.startswith("-"):
                option = deobfuscated.split("=", 1)[0]
                if wrapper == "env" and (option == "--split-string" or deobfuscated.startswith("-S")):
                    # The split string and remaining argv form ONE command, handled
                    # by _env_split_payload; the suffix is not a new executable.
                    break
                queries = _COMMAND_WRAPPER_NON_EXECUTING_OPTIONS.get(wrapper, set())
                if option in queries or (wrapper == "command" and not option.startswith("--")
                                         and set(option[1:]) & {"v", "V"}) or (
                        wrapper == "sudo" and _is_query_option("sudo", option)):  # `-nl`, not `-ul`
                    break
                skip_arg = "=" not in deobfuscated and option in _COMMAND_WRAPPER_OPTIONS_WITH_ARG.get(wrapper, set())
                continue
            if positionals:
                positionals -= 1
                continue
            if _ENV_ASSIGNMENT_RE.fullmatch(word):
                continue
            yield (word_start, word_end, word)
            if name not in _COMMAND_WRAPPER_WORDS:
                break
            wrapper, options = name, True
            positionals = _COMMAND_WRAPPER_POSITIONAL_ARGS.get(name, 0)


def _shell_command_segment(command: str, start: int) -> str:
    """Bound a candidate to its command, preserving quoted argument bytes. The ``&``/``|`` of a ``2>&1``,
    ``<&3``, ``>|`` or ``&>`` redirection is part of the command, not a separator."""
    end = len(command)
    redirect_end = -1  # end of an unquoted, unescaped `<`/`>` (a quoted or escaped one is a literal)
    for kind, i, j, quote in _scan_shell(command, start, subst="uq", brace=True, comments=True):
        if kind == "char" and quote is None and ((command[i] == "&" and (redirect_end == i or command.startswith(">", j))) or (command[i] == "|" and redirect_end == i and command[i - 1] == ">")):
            continue
        redirect_end = j if kind == "char" and quote is None and command[i] in "<>" else -1
        if kind == "comment" or (kind == "char" and quote is None and command[i] in ";&|\n)`"):
            end = i
            break
    return command[start:end].strip()


