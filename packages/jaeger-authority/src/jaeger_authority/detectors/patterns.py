"""Dangerous and hardline shell-command detectors for jaeger-authority."""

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
    _contains_shell_carrier,
    _mask_quoted_prose,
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
from .dangerous_catalog import (
    DANGEROUS_PATTERNS,
    DANGEROUS_PATTERNS_COMPILED,
    SMART_MANUAL_ONLY_DESCRIPTIONS,
    _CONTENT_RULE_DESCRIPTIONS,
    _CUSTOM_MATCHERS,
    _DEV_TCP_REDIRECT_DESCRIPTION,
    _GIT_PUSH_ARG_START,
    _PATTERN_KEY_ALIASES,
    _PIPE_REMOTE_TO_SHELL_DESCRIPTION,
    _PS_DELETE_VERB,
    _PS_EXE_AT_COMMAND_POSITION,
    _PS_FORCE,
    _PS_FORCE_ONLY_F,
    _PS_LAUNCHER_OPTIONS,
    _PS_PIPE_ALIAS_DESCRIPTION,
    _PS_QUOTED_SCRIPT_LAUNCHERS,
    _PS_RECURSE,
    _QUOTE_MASKED_DANGEROUS_DESCRIPTIONS,
    _REG_WRITE_VERB,
    _REMOVED_PATTERN_KEY_ALIASES,
    _approval_key_aliases,
)
from .shell_deobfuscation import (
    _BASH_OPTIONS_WITH_ARG,
    _BASH_SHORT_OPTION_LETTERS,
    _BRACE_ALTERNATION_RE,
    _COMMAND_WRAPPER_NON_EXECUTING_OPTIONS,
    _COMMAND_WRAPPER_OPTIONS_WITH_ARG,
    _COMMAND_WRAPPER_POSITIONAL_ARGS,
    _COMMAND_WRAPPER_WORDS,
    _ENV_ASSIGNMENT_RE,
    _FALLBACK_MATCH_SUFFIX,
    _GATEWAY_LIFECYCLE_SPLICE_DESCRIPTION,
    _GREP_OPTIONS_WITH_ARG,
    _GREP_SHORT_OPTIONS_WITH_ARG,
    _INTERPRETER_EXEC_FLAGS,
    _INTERPRETER_NAME_RES,
    _INTERPRETER_WITH_ARG,
    _LINE_CONTINUATION_RE,
    _MALFORMED_EXEC_DESCRIPTION,
    _MAX_EVAL_NESTING,
    _MAX_SUBSTITUTION_DEPTH,
    _PARAM_DEFAULT_RE,
    _PARAM_REPLACEMENT_RE,
    _PARSER_LIMIT_DESCRIPTION,
    _READ_TOOL_EXEC_FLAGS,
    _READ_TOOL_LONG_OPTIONS_WITH_ARG,
    _READ_TOOL_SHORT_OPTIONS_WITH_ARG,
    _SCAN_INCOMPLETE_DESCRIPTION,
    _SHELL_COMMAND_TRANSITIONS,
    _SHELL_REDIRECTION_RE,
    _SIMPLE_SHELL_LITERAL_RE,
    _SUDO_OPTIONS_WITH_ARG,
    _bash_exec_payload,
    _command_parser_limit_exceeded,
    _deobfuscate_shell_word,
    _deobfuscate_shell_word_for_detection,
    _eval_payload,
    _eval_payloads,
    _execution_flag_findings,
    _interpreter_exec_flag,
    _interpreter_family,
    _iter_shell_command_starts,
    _iter_shell_command_word_spans,
    _iter_top_level_shell_segments,
    _literal_command_substitution_output,
    _lower_preserving_flags,
    _mark_command_starts,
    _nested_payloads,
    _normalize_command_for_detection,
    _powershell_command_payload,
    _read_shell_word,
    _read_tool_exec_flag,
    _replace_simple_command_substitutions,
    _replace_simple_shell_expansions,
    _shell_command_segment,
    _shell_segment_tokens,
    _skip_shell_whitespace,
    _splice,
    _strip_shell_word_syntax,
)





def _check_sudo_stdin_guard(command: str) -> tuple:
    """Detect sudo reading a password from stdin without SUDO_PASSWORD configured -> (is_blocked,
    description); see :mod:`jaeger_authority.detectors.sudo_stdin`."""
    from .sudo_stdin import check_sudo_stdin_guard  # health: allow PLC0415 -- the guard module builds on this module's shell parser and the gate imports the guard from here

    return check_sudo_stdin_guard(command)


def detect_hardline_command(command: str) -> tuple:
    """Check hardline patterns (NEVER bypassable, even in YOLO) -> (is_hardline, description). The size
    and real-nesting limits refuse. A scan that runs out of its step budget refuses only when the
    linear :func:`_hardline_fallback` matches a rule; otherwise it returns (False, None) and
    :func:`detect_dangerous_command` reports it as a finding only a human may approve, once."""
    complete = True
    try:
        with _parser_budget.parser_budget(command):
            verdict = _detect_hardline_command(command)
    except RecursionError:
        verdict = (True, _PARSER_LIMIT_DESCRIPTION)
    except _parser_budget.ParserBudgetExceeded:
        fallback = _hardline_fallback(command)
        verdict, complete = ((True, fallback + _FALLBACK_MATCH_SUFFIX) if fallback else (False, None)), False
    _parser_budget.record_scan(command, complete)
    return verdict


# Where a command may start, for the fallback below: separators, grouping, substitution openers,
# quotes (so `sh -c "mkfs …"` exposes its payload) and the compound-command keywords. The
# quote-free variant keeps quotes out (they are deleted) and `${` intact, so `rm -rf ${HOME}` holds.
_FALLBACK_COMMAND_START_RE = re.compile(
    r"\$\(|[;&|(){}`'\"\n]|(?<![\w./-])(?:if|then|else|elif|do|while|until|!)(?=\s)")
_FALLBACK_UNQUOTED_START_RE = re.compile(
    r"\$\(|[;&|()`\n]|(?<!\$)\{|\}|(?<![\w./-])(?:if|then|else|elif|do|while|until|!)(?=\s)")


def _hardline_fallback(command: str) -> str | None:
    """The hardline rule a budget-tripped command may hold, from a linear over-approximation.

    The full scan finds command positions with a quote-aware walk; when it runs out of budget, a
    verb it never reached (`true; reboot`, `(reboot)`, `sudo reboot`, `bash -c 'rm -rf /'` after a
    few hundred benign lines) must still refuse, not become an approvable prompt. Every rule runs
    over the raw, the `$'…'`-expanded and the normalized text, each as is and with every possible
    command start turned into a line break, and again with quote characters deleted (so `r$'m'`,
    `"of=/dev/sda"` and `${HOME}` read as the shell reads them). That treats quoted prose as code
    (false refusals) and adds no super-linear pattern. It is not complete: what it misses gets the
    human-only once/deny prompt."""
    for text in (command, expand_ansi_c_quotes(command), _normalize_command_for_detection(command)):
        lowered = text.lower()
        unquoted = lowered.replace("'", "").replace('"', "")
        for variant in (lowered, _FALLBACK_COMMAND_START_RE.sub("\n", lowered),
                        unquoted, _FALLBACK_UNQUOTED_START_RE.sub("\n", unquoted)):
            for pattern_re, description, _quote_masked in HARDLINE_PATTERNS_COMPILED:
                if pattern_re.search(variant):
                    return description
    return None


def hardline_scan_incomplete(command: str) -> bool:
    """True when the hardline scan of *command* ran out of budget before reading all of it, or when
    the command may expand text as a prompt string (:func:`_may_expand_prompt_string`)."""
    complete = _parser_budget.recorded_scan(command)
    if complete is None:
        detect_hardline_command(command)
        complete = _parser_budget.recorded_scan(command)
    return complete is False or _may_expand_prompt_string(command)


# Bash expands `${name@P}` and, under `set -x`, PS4 as prompt strings: prompt escapes are decoded
# (`\140` is a backtick) and, with `promptvars` on (the default), command substitution then runs, so
# a value that reads as data (`a='\140touch marker\140'`) executes when expanded. The other
# @-transforms (Q K k A a E u U L) do not prompt-expand: they produce a word that is not re-parsed —
# no more hidden than a plain `$name`.
_QUOTE_CHARS = str.maketrans("", "", "'\"\\")


def _may_expand_prompt_string(command: str) -> bool:
    """Whether *command* contains ``@P}`` or names PS4, wherever it appears.

    Bash only accepts the operator as a literal ``@P}`` (modulo backslash-newline), so the text test
    is exact for what runs, but where it runs is not judged: heredoc bodies, ANSI-C quoting, quotes
    inside ``$(…)`` and carriers such as ``xargs bash -c`` or ``trap`` make a quote or comment walk
    disagree with bash. A quoted or commented mention is flagged too. PS4 is matched as a substring
    with quotes and backslashes removed (``export P"S4"=…`` assigns it), with no name boundary: an
    option cluster can carry the name (``printf -vPS4``), so ``GPS4`` or ``$PS40`` prompt too. Both
    checks also run on the ``$'…'``-decoded text, as the hardline floor reads it: a shell started
    with ``bash -c $'${a@\\x50}'`` reads the decoded operator. Both are linear in the length."""
    return any(_names_prompt_expansion(text) for text in (command, expand_ansi_c_quotes(command)))


def _names_prompt_expansion(command: str) -> bool:
    text = command.replace("\\\n", "")  # bash joins backslash-newline before it reads `${`
    return "@P}" in text or "PS4" in text.translate(_QUOTE_CHARS)


def _detect_hardline_command(command: str) -> tuple:
    if _command_parser_limit_exceeded(command):
        return (True, _PARSER_LIMIT_DESCRIPTION)
    # The malformed-quoting verdict needs the author's quote state. Normalization strips escapes
    # (`\"` -> `"`), so a shell-valid pattern like `grep -o "[^\"]*"` lexed as unterminated and was
    # reported as a hardline block (118 of 125 hardline blocks in one week of real use, every one a
    # benign grep). Only quoted newlines are masked: they are data, and masking keeps quoting intact.
    # Read the floors' sources: the raw command (a body may be a script something runs later) and the
    # body-dropped copies (a body quote can hide a grep after the terminator from the raw read).
    for source in heredoc_scan_sources(command, _SHELL_NAMES_RE, floors=True):
        if _grep_safe_detection_variant(_mask_quoted_newlines(expand_ansi_c_quotes(source)))[1]:
            return (True, _MALFORMED_EXEC_DESCRIPTION)
    from .wrappers import hardline_detection_variants

    # The -WhatIf preview exemption holds only when every guarded statement previews on its own (judged on the raw
    # command: masking a quoted newline joins statements); otherwise those rules apply without it.
    patterns = HARDLINE_PATTERNS_COMPILED
    if "whatif" in command.lower() and not whatif_preview_is_real(command):
        patterns = _HARDLINE_PATTERNS_NO_WHATIF
    capped: list[str] = []
    for command_variant in hardline_detection_variants(command, capped=capped):
        variant_lower = command_variant.lower()
        masked_lower: str | None = None
        for pattern_re, description, quote_masked in patterns:
            if quote_masked and masked_lower is None:
                # Positionless rules see quoted prose as DATA, except under shell carriers
                # (sh -c, eval, source) whose quoted argument is code — those scan raw. bash -c
                # payloads also surface as their own raw variants via _execution_flag_findings.
                masked_lower = (
                    variant_lower if _contains_shell_carrier(command_variant)
                    else _mask_quoted_prose(command_variant).lower()
                )
            if pattern_re.search(masked_lower if quote_masked else variant_lower):
                return (True, description)
    # eval code nested past _MAX_EVAL_NESTING was not inspected: fail closed like the other parser limits.
    return (True, _PARSER_LIMIT_DESCRIPTION) if capped else (False, None)

def _command_detection_variants(
        command: str, eval_depth: int = 0, capped: list[str] | None = None, *, floors: bool = False):
    """Variants of the command with provably inert heredoc bodies dropped (#140704).

    A quote in a body (`it's`) desynced every quote-aware pass and hid the command after the
    heredoc; body lines projected as commands. `cat` bodies are data for the dangerous-prompt layer
    (unless the string runs the written file); the hardline and deny floors (*floors*) also scan the
    raw command, as main does. python/osascript dropped copies are scanned
    IN ADDITION. Bodies a shell runs (`bash <<EOF`, `cat <<EOF | sh`, `ssh host <<EOF`) and
    unterminated/mis-parsed `<<` stay.
    """
    seen: set[str] = set()
    for source in heredoc_scan_sources(command, _SHELL_NAMES_RE, floors=floors):
        for variant in _single_command_detection_variants(source, eval_depth, capped, floors=floors):
            if variant not in seen:
                seen.add(variant)
                yield variant


def _single_command_detection_variants(
        command: str, eval_depth: int = 0, capped: list[str] | None = None, *, floors: bool = False):
    from .wrappers import literal_heredoc_bodies
    # Mask quoted newlines BEFORE normalization: normalization strips escapes (\" -> ") and ""
    # pairs, corrupting quote tracking (`echo "a\""` becomes an unterminated quote) so masking
    # afterwards could swallow a REAL unquoted newline separator. The raw command carries faithful quote state
    # once $'...' is rewritten as plain single quotes (`$'\''` otherwise desyncs every quote-aware scanner).
    command = expand_ansi_c_quotes(command)
    normalized = _normalize_command_for_detection(_mask_quoted_newlines(command))
    # Quote-aware grep parsing hides only structurally identified pattern operands; malformed or
    # ambiguous input stays byte-for-byte intact.
    grep_safe, _ = _grep_safe_detection_variant(normalized)
    seen = {grep_safe}
    yield grep_safe

    def fresh(variant: str) -> bool:
        if not variant or variant in seen:
            return False
        seen.add(variant)
        return True

    # Windows-path variant: normalization strips backslashes as shell escapes, so `del C:\Users\me\.ssh\id_rsa`
    # reaches the patterns as `del C:Usersme.sshid_rsa`. When the RAW command has a drive-letter or UNC backslash
    # path, also yield a variant with backslashes flattened to `/` BEFORE normalization. Gated on a real path shape so
    # POSIX escape semantics (`echo a\"b`) are untouched elsewhere.
    # See #69472.
    pending = [(normalized, eval_depth)]
    if re.search(r"(?:[A-Za-z]:|\\\\)[\\\\]", command) or re.search(r"[A-Za-z]:\\", command):
        win_variant = _normalize_command_for_detection(_mask_quoted_newlines(command.replace("\\", "/")))
        if fresh(win_variant):
            yield win_variant
            # Its payloads too: from the normalized text `pwsh -c "ls; ri -r C:\\"` loses the root's slash.
            pending.append((win_variant, eval_depth))
        # Its command starts (`a; rd /s /q C:\`): marked on the RAW command (faithful quote state), then flattened.
        marked_win = _normalize_command_for_detection(
            _mark_command_starts(_mask_quoted_newlines(command), marker=" \n").replace("\\", "/"))
        if fresh(marked_win):
            yield marked_win
    # Program-bearing options are parsed in their owning command's context; surfacing only the payload lets the
    # hardline floor inspect what will actually run without promoting similar flags or quoted prose.
    while pending:
        source, depth = pending.pop()
        for payload, payload_depth in _nested_payloads(source, depth, capped):
            if fresh(payload):
                yield payload
                # A payload may start with an option-looking program and then invoke a hardline command
                # after a separator; mark its starts.
                marked_payload = _mark_command_starts(payload)
                if marked_payload != payload and fresh(marked_payload):
                    yield marked_payload
                pending.append((payload, payload_depth))
    if capped:  # the caller fails closed; the passes below would only rescan the chain
        return
    # Payloads parsed from NORMALIZED text lost their escapes before their own quote expansion ran
    # (`bash -c "$'\\x72\\x6d' -rf /"` reached the patterns as `$'x72x6d'`). Parse the raw argument
    # too and treat it as new shell input; each payload is shorter than its source, so recursion ends.
    for payload, payload_depth in _nested_payloads(_mask_quoted_newlines(command), eval_depth, capped):
        if payload != command:
            for variant in _command_detection_variants(payload, payload_depth, capped, floors=floors):
                if fresh(variant):
                    yield variant
    # Subshell `(cmd)` / brace-group `{ cmd; }` openers put `cmd` at a real command position the flat `_CMDPOS`
    # patterns can't see (adding `(`/`{` there would match quoted prose like `--title "(reboot)"`). Insert a newline
    # at each start the QUOTE-AWARE tokenizer found instead; this covers every `_CMDPOS` rule in one place.
    marked = _mark_command_starts(grep_safe)
    if marked != grep_safe and fresh(marked):
        yield marked
    # Every variant above tracks quotes on NORMALIZED text, where `\"` has already become `"`. That
    # flips quote parity, so in `cat "f\"n.txt"; rm -rf /` the `; rm` start sat "inside" a phantom
    # quote, no start was marked, and the hardline floor let it through. Mark starts on the RAW
    # command (only quoted newlines masked), then normalize; the leading space keeps the marker
    # from being eaten as a `\<newline>` continuation when the preceding text ends in a backslash.
    faithful = _normalize_command_for_detection(_mark_command_starts(_mask_quoted_newlines(command), marker=" \n"))
    if fresh(faithful):
        yield faithful
    # An escaped separator is literal text inside its word (`git push -o ci\;skip -f`), but
    # normalization strips the backslash and leaves a real `;` that ends a segment-bounded match.
    # The same holds for an escaped space or quote inside an option value (`git -C my\\ repo push -f`).
    joined = _join_escaped_word_chars(command)
    if joined != command and fresh(variant := _normalize_command_for_detection(_mask_quoted_newlines(joined))):
        yield variant
    yield from filter(fresh, [unquoted_word_variant(command, _iter_shell_command_word_spans, _normalize_command_for_detection, _mark_command_starts)])  # rm '-rf' X (#131539)
    # Quoting/escaping can spell an executable in pieces (r\m, r''m). Keep that deobfuscation scoped
    # to command words so arguments don't false-positive.
    # One variant with EVERY command word deobfuscated, not one full-length variant per word: a heredoc
    # body of quoted lines has hundreds of quoted command words, and per-word variants made both
    # detection passes O(words * len) — minutes of GIL-held regex on a 15 KB command (#113535).
    # Spans arrive out of order (loop/conditional bodies after their keywords) and can nest (a
    # backtick word and the command inside it), so apply them sorted; spans overlapping an applied
    # one wait for the next round, one combined variant per nesting level.
    pending = sorted(
        ((word_start, word_end, deobfuscated) for word_start, word_end, word in _iter_shell_command_word_spans(normalized)
         if (deobfuscated := _deobfuscate_shell_word_for_detection(word)) and deobfuscated != word),
        key=lambda span: span[:2],
    )
    while pending:
        applied, carry, cursor = [], [], 0
        for span in pending:
            if span[0] < cursor:
                carry.append(span)
            else:
                applied.append(span)
                cursor = span[1]
        variant = _splice(normalized, applied)
        # A dequoted verb after a separator (`ls; "reboot"`) reaches _CMDPOS only once its start is marked; not inside
        # a quoted-delimiter heredoc fed to a non-shell (that body is literal data).
        yield from filter(fresh, (variant, _mark_command_starts(variant, skip=literal_heredoc_bodies(variant))))
        pending = carry


def _is_verification_artifact_cleanup(command: str) -> bool:
    """Return whether *command* only removes one Hermes ad-hoc temp script."""
    try:
        argv = shlex.split(command, posix=True)
    except ValueError:  # health: allow JH001 -- fail-closed shell parser/detector fallback on malformed input
        return False
    if len(argv) != 3 or argv[0] != "rm" or argv[1] != "-f":
        return False
    operand = argv[2]
    temp_dir = os.path.realpath(tempfile.gettempdir())
    basename = os.path.basename(operand)
    return (
        operand == os.path.join(temp_dir, basename)
        and os.path.dirname(os.path.realpath(operand)) == temp_dir
        and re.fullmatch(r"hermes-(?:verify|ad-hoc)-[A-Za-z0-9_.-]+", basename) is not None
    )


def _is_shell_token_spliced_gateway_lifecycle(command: str) -> bool:
    """Catch gateway-lifecycle verbs spelled with quote splicing.
    Backslash splicing (``kick\\start``) is undone by normalization, but quote splicing is not:
    ``_deobfuscate_shell_word_for_detection`` is deliberately scoped to command-position words
    (widening it would let quoted prose like ``git commit -m "rm -rf /"`` match), and the spliced
    verb is an ARGUMENT, so ``launchctl kick"start" -k gui/501/ai.hermes.gateway`` auto-approved.
    Delegates to ``cron.lifecycle_guard`` (shlex-tokenized, anchored on a hermes-gateway
    identifier). Runs last so an ordinary pattern match keeps its more specific reason; this layer
    only prompts — the non-bypassable block still lives in ``cron.lifecycle_guard``.

    ``_normalize_command_for_detection`` strips backslash escapes, so ``kick\\start`` already reaches the
    launchctl pattern above. See #80269.
    """
    try:
        from cron.lifecycle_guard import contains_gateway_lifecycle_command
    except Exception:  # health: allow JH001 -- fail-closed shell parser/detector fallback on malformed input
        return False
    return contains_gateway_lifecycle_command(command)


def _upload_flag_owner_ranges(command: str) -> tuple[list[int], list[int]]:
    """Merged ``(starts, ends)`` of the ranges where an upload flag may belong to curl/wget.
    ``awk -F``, ``cut -d`` and ``sort -t`` share the flag letters but take a delimiter and upload
    nothing. A range runs from a curl/wget word (``xargs curl``, ``ssh host curl``) or a word that
    may expand to one to the end of its simple command, and covers the inside of a quoted word
    (``eval "curl -d …"``, ``ssh host "curl …"``) that another program may re-parse as a command.
    Built once per command, so many delimiter flags cost one parse instead of one parse each."""
    ranges = []
    for start, _, _ in _iter_shell_command_word_spans(command):
        end = start + len(_shell_command_segment(command, start))
        pos = start
        while pos < end:
            redirect = _SHELL_REDIRECTION_RE.match(command, _skip_shell_whitespace(command, pos))
            if redirect:  # ``ssh host >/dev/null curl …``: a redirection does not end the command
                _, pos, _ = _read_shell_word(command, redirect.end())
                continue
            word_start, pos, word = _read_shell_word(command, pos)
            if word_start == pos:
                break
            if _word_may_run_curl_or_wget(word):
                ranges.append((word_start, end))
                break
            if any(ch.isspace() for ch in command[word_start:pos]):
                ranges.append((word_start + 1, pos))
    starts: list[int] = []
    ends: list[int] = []
    for range_start, range_end in sorted(ranges):
        if ends and range_start <= ends[-1]:
            ends[-1] = max(ends[-1], range_end)
        else:
            starts.append(range_start)
            ends.append(range_end)
    return starts, ends


def _upload_flag_owned_by_curl_or_wget(owner_ranges: tuple[list[int], list[int]], flag_start: int) -> bool:
    """True when the upload flag at *flag_start* lies in a range from :func:`_upload_flag_owner_ranges`."""
    starts, ends = owner_ranges
    index = bisect.bisect_right(starts, flag_start) - 1
    return index >= 0 and flag_start < ends[index]


def _word_may_run_curl_or_wget(word: str) -> bool:
    """True for a curl/wget word (also ``curl.exe``, ``C:\\tools\\curl.exe``) or a word whose command
    name holds an unresolved expansion (``$CURL``, ``"$(which curl)"``, ``/usr/bin/$CURL``,
    ``c${suffix}``): what it runs is unknown without executing the shell."""
    names = (os.path.basename(_deobfuscate_shell_word_for_detection(word)), re.split(r"[\\/]", word)[-1])
    if any(name.lower().removesuffix(".exe") in ("curl", "wget") for name in names):
        return True
    # A glob in the name (``/usr/bin/cur[l]``, ``wge*``) may match curl/wget.
    if any(fnmatch.fnmatchcase(tool, name.lower()) for name in names if any(c in name for c in "*?[")
           for tool in ("curl", "wget", "curl.exe", "wget.exe")):
        return True
    unquoted = word.lstrip("'\"")
    if unquoted.startswith(("$", "`")):
        return True
    # An option (``-d``) or assignment (``x="$A"``) cannot name the command being run; ``c${s:=url}`` can.
    return not unquoted.startswith("-") and not _ENV_ASSIGNMENT_RE.fullmatch(word) and ("$" in word or "`" in word)


def _quoted_text_is_executed(variant: str, pattern_re: "re.Pattern[str] | _PipeRemoteToShellMatcher") -> bool:
    """Whether a launcher (ssh, cmd /c, iex, a shell carrier, pwsh) at command position runs the quoted
    delete as code: the delete must sit in that launcher's own command, or be piped into a PowerShell
    reading stdin (`echo "..." | pwsh -`). A launcher word elsewhere (`echo ssh "..."`, `pwsh -v &&
    echo "..."`) leaves the quoted text prose."""
    prev_start = None
    for start, _, word in _iter_shell_command_word_spans(variant):
        stage_start, prev_start = prev_start, start
        name = os.path.basename(_deobfuscate_shell_word_for_detection(word)).lower().removesuffix(".exe")
        if name not in _PS_QUOTED_SCRIPT_LAUNCHERS:
            continue
        segment = _lower_preserving_flags(_shell_command_segment(variant, start))
        if name == "cmd" and not re.match(r"cmd(?:\.exe)?\s+/[ck]\b", segment, _RE_FLAGS):
            continue
        if pattern_re.search(segment):
            return True
        # `echo "gci | ri -r" | pwsh -`: the stage piped in is the previous command word's own text.
        before = variant[stage_start or 0:start].rstrip()
        if name in ("pwsh", "powershell") and stage_start is not None and before.endswith("|") \
                and not before.endswith("||") and pattern_re.search(_lower_preserving_flags(before)):
            return True
    return False


def _iter_dangerous_descriptions(command: str, only: frozenset[str] | None = None):
    """Yield the description (= pattern key) of every dangerous match, in detection order; may repeat.
    *only* restricts the scan to those pattern rules and skips the parser-limit, execution-flag and
    gateway-splice checks, which no content rule is."""
    if _command_parser_limit_exceeded(command):
        if only is None:
            yield _PARSER_LIMIT_DESCRIPTION
        return
    if _is_verification_artifact_cleanup(command):
        return
    if only is None:
        # First, on the raw command: the osascript keys are manual-only, so they must lead the findings
        # (`do shell script "rm ..."` would otherwise surface as a guardian-reviewable rm rule).
        yield from sorted(classify_osascript(unicodedata.normalize("NFKC", command.replace("\x00", ""))))
    patterns = DANGEROUS_PATTERNS_COMPILED if only is None else [
        (pattern_re, description) for pattern_re, description in DANGEROUS_PATTERNS_COMPILED if description in only
    ]
    capped: list[str] = []
    for command_variant in _command_detection_variants(command, capped=capped):
        command_lower = _lower_preserving_flags(command_variant)
        masked_lower: str | None = None
        for pattern_re, description in patterns:
            if description in _QUOTE_MASKED_DANGEROUS_DESCRIPTIONS or description == _PS_PIPE_ALIAS_DESCRIPTION:
                if masked_lower is None:
                    masked_lower = _lower_preserving_flags(
                        _mask_quoted_prose(command_variant)
                    )
                if pattern_re.search(masked_lower) or (
                    description == _PS_PIPE_ALIAS_DESCRIPTION and pattern_re.search(command_lower)
                    and _quoted_text_is_executed(command_variant, pattern_re)  # ty: ignore[invalid-argument-type]  # a regex row
                ):
                    yield description
            elif description == _CREDENTIAL_UPLOAD_DESCRIPTION:
                matches = list(pattern_re.finditer(command_lower))  # ty: ignore[missing-union-attribute]  # a regex row
                owner_ranges = _upload_flag_owner_ranges(command_lower) if matches else ([], [])
                if any(_upload_flag_owned_by_curl_or_wget(owner_ranges, match.start()) for match in matches):
                    yield description
            elif pattern_re.search(command_lower):
                yield description
    if capped and only is None:
        yield _PARSER_LIMIT_DESCRIPTION
    if only is not None:
        # The variation-selector check is a content rule too, so the content-only scan keeps it.
        if _INVISIBLE_UNICODE_DESCRIPTION in only and _HIDDEN_VARIATION_SELECTOR_RE.search(command):
            yield _INVISIBLE_UNICODE_DESCRIPTION
        return
    normalized = _normalize_command_for_detection(command)
    for description, _ in _execution_flag_findings(normalized):
        yield description
    if _is_shell_token_spliced_gateway_lifecycle(command):
        yield _GATEWAY_LIFECYCLE_SPLICE_DESCRIPTION
    if _HIDDEN_VARIATION_SELECTOR_RE.search(command):
        yield _INVISIBLE_UNICODE_DESCRIPTION


def detect_dangerous_command(command: str) -> tuple:
    """Check dangerous patterns -> (is_dangerous, pattern_key, description) for the first match."""
    try:
        with _parser_budget.parser_budget(command):
            description = next(_iter_dangerous_descriptions(command), None)
    except _parser_budget.ParserBudgetExceeded:
        description = _SCAN_INCOMPLETE_DESCRIPTION
    except RecursionError:
        description = _PARSER_LIMIT_DESCRIPTION
    if description is None and hardline_scan_incomplete(command):
        description = _SCAN_INCOMPLETE_DESCRIPTION
    if description is None:
        return (False, None, None)
    return (True, description, description)


def detect_content_rule_keys(command: str) -> list[str]:
    """Pattern keys of every content-level rule (``_CONTENT_RULE_DESCRIPTIONS``) the command matches,
    wherever they fall in detection order. The approval gates require consent for these on top of
    the first match, so an approved pipe-to-shell cannot wave through a credential upload."""
    try:
        with _parser_budget.parser_budget(command):
            return list(dict.fromkeys(_iter_dangerous_descriptions(command, only=_CONTENT_RULE_DESCRIPTIONS)))
    except (_parser_budget.ParserBudgetExceeded, RecursionError):  # health: allow JH001 -- fail-closed shell parser/detector fallback on malformed input
        # Safe only because the hardline scan walks every variant under an equal budget, so it ran
        # out too, and the gates then require a one-shot approval for the whole command (pinned).
        return []
