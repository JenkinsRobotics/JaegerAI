"""Dangerous shell-command regex catalog and legacy approval-key aliases."""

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



# ---- Dangerous command patterns -----------------------------------------------------------
# PowerShell accepts any unambiguous parameter prefix (``-r`` is ``-Recurse``, ``-fo`` is
# ``-Force``), so spelling the switches out in full misses ``ri -r -fo``. On Remove-Item and
# Remove-ItemProperty ``-f`` alone is ambiguous with ``-Filter`` and refuses to run; on
# Stop-Process and Stop-Service ``-Force`` is the only F parameter, so ``-f`` already means it.
_PS_RECURSE = r"-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?\b"
_PS_FORCE = r"-fo(?:r(?:c(?:e)?)?)?\b"
_PS_FORCE_ONLY_F = r"-f(?:o(?:r(?:c(?:e)?)?)?)?\b"
_PS_DELETE_VERB = r"(?:remove-item|rmdir|erase|del|rd|ri|rm)"
# powershell/pwsh as the program a command runs: line start, a shell separator, or a launcher
# (sudo -u bob, env FOO=1, timeout 5, xargs, wsl, cmd /c, ssh -p 22 <host>; option tokens may carry
# one value; ssh and cmd /c may quote the remote command), with an optional directory prefix (`C:\\...\\powershell.exe`). The prefix excludes
# `(){}` and backticks so a run of them is not re-scanned from every position (quadratic). Likewise
# for blank-line runs: the whitespace before the program is possessive (the prefix class excludes
# whitespace, so nothing is lost) and, as in _CMDPOS, only the last newline of a run starts a match.
_PS_LAUNCHER_OPTIONS = r"(?:\s+-\S+(?:\s+[^\s;&|=-][^\s=]*(?!\S))?|\s+\w+=\S*)*"
_PS_EXE_AT_COMMAND_POSITION = (
    r"(?:^|[;&|({`]|\n(?![^\S\n]*+\n)"
    r"|(?:^|[;&|({`]|\n(?![^\S\n]*+\n))\s*+(?:sudo|doas|env|exec|nohup|start|time|nice|command|xargs|wsl|busybox|timeout\s+\S+)"
    + _PS_LAUNCHER_OPTIONS + r"\s"
    r"|\bcmd(?:\.exe)?\s+/[ck]\s+[\"']?"
    r"|(?:^|[;&|({`]|\n(?![^\S\n]*+\n))[^\S\n]*+ssh(?:[^\S\n]+-[^\s;&|]+(?:[^\S\n]+[^\s;&|-][^\s;&|]*)?)*[^\S\n]+[^\s;&|-][^\s;&|]*[^\S\n]+[\"']?)"
    r"\s*+(?:[^\s;&|\"'(){}\x60]*[\\/])?(?:powershell|pwsh)(?:\.exe)?(?=\s)"
)

# An argument may open with a quote the shell strips (`"-f"`, `'+main'`, `"--force"`).
_GIT_PUSH_ARG_START = r'''\s["']?'''
_DEV_TCP_REDIRECT_DESCRIPTION = "reverse shell via /dev/tcp or /dev/udp redirect"
# PowerShell verbs/aliases that write a registry key when given a provider path.
_REG_WRITE_VERB = r'(?:sp|si|ni|set-item|new-item|md|mkdir)'

DANGEROUS_PATTERNS = [
    # A drive letter is a root too (`rm X:/f`; `X:\f` arrives as `X:/f` via the Windows-path variant).
    (r'\brm\s+(-[^\s]*\s+)*["\']?(?:[a-z]:)?/', "delete in root path"),
    (r'\brm\s+-[^\s]*r', "recursive delete"),
    (r'\brm\s+--recursive\b', "recursive delete (long flag)"),
    # GNU rm permutes options, so flags may FOLLOW operands (`rm build/ -rf`). The operand run
    # cannot cross a command separator (so `rm foo | grep -r` is not attributed to rm), a quote,
    # or a bare ` -- ` end-of-options (after which `-rf` is a literal filename). The flag token
    # must follow whitespace so the `r` in long options like `--registry` does not count.
    (r'\brm\s+(?!--(?:\s|$))(?:(?!\s--(?:\s|$))[^\n"\';|&])*\s' r'(?:-[a-z]*r[a-z]*\b|--recursive\b)',
     # GNU rm permutes options, so a recursive flag group may legally FOLLOW the operands: `rm build/ -rf`,
     # `rm build/ -r -f`, and `rm build/ --recursive --force` are all equivalent to the flags-first
     # spellings the two patterns above catch — without this rule they run with no approval prompt at all.
     # Port of openai/codex#33464 ("recognize force options when they follow operands").
     "recursive delete (flags after operands)"),

    # Windows cmd/powershell destructive built-ins: gate only when executed through the shell so
    # prose/filenames containing "del"/"rd" do not trip.
    (r'\bcmd(?:\.exe)?\s+/(?:c|k)\s+.*\b(?:del|erase|rd|rmdir)\b', "Windows cmd destructive delete"),
    # PowerShell runs the verb as default positional arg (no -Command needed); anchor the verb to command
    # position (after leading -Flag switches and optional -Command/-c) so `-File c:\del-logs\run.ps1` is not caught.
    (r'\b(?:powershell|pwsh)(?:\.exe)?\b(?:\s+-\S+)*\s+(?:-(?:command|c)\s+)?["\']?' + _PS_DELETE_VERB + r'\b', "Windows PowerShell destructive delete"),
    # The same delete later in the script: `powershell -NoProfile "gci C:\\data | ri -r -fo"` (Windows
    # PowerShell runs a positional argument as the command) puts the verb after a pipe, `;` or a
    # `{ }` block, where the rule above walks past it. Like that rule, no switch is required:
    # `gci -Recurse -File | ri` deletes every file with none. The executable must be at command
    # position (or behind sudo/cmd /c/ssh <host>) and the quote must open its first non-flag argument,
    # so `echo powershell "gci | ri"`, `pwsh -v; jq ".a | del(.b)"` and `cd ~/powershell-scripts &&
    # git grep "a|rd"` stay quiet, and an outer-shell `powershell -c Get-Date; rm notes.txt` is left
    # to the rm rules. The span runs to the OUTER quote, so a nested `'C:\\work dir'` cannot end it.
    (_PS_EXE_AT_COMMAND_POSITION + r'(?:\s+-\S+)*\s+(?:"[^"\n]*|\'[^\'\n]*)[|;{(]\s*' + _PS_DELETE_VERB + r'(?![\w-])',
     "Windows PowerShell destructive delete (later in the script)"),
    (r'\b(?:powershell|pwsh)(?:\.exe)?\b.*\s-(?:encodedcommand|enc|e)\b', "PowerShell encoded command execution"),
    # ── Windows destructive tier: native Windows EXEs/cmdlets reachable from ANY backend on a
    # Windows host (incl. git-bash). Input is lowercased by the variant loop, so patterns are
    # lowercase. Each requires the destructive flag/verb so benign usage (`taskkill /IM app.exe`,
    # `reg query`, `icacls file`) does NOT prompt. Bare Remove-Item form (ACP clients, pwsh-default
    # SSH hosts, or compound commands where `powershell` appeared earlier).
    # See #69472.
    # PowerShell accepts any unambiguous parameter prefix: `-r`/`-rec`/`-recurs` are -Recurse,
    # `-fo`/`-forc` are -Force (validated on Windows PowerShell 5.1, #144024).
    (r'\bremove-item\b[^\n;|&]*\s(?:' + _PS_RECURSE + r'|' + _PS_FORCE + r')', "PowerShell destructive delete (Remove-Item)"),
    # Remove-Item aliases after a pipe — `gci C:\data | ri -r -fo` runs the same recursive forced
    # delete from a positional script whose first command is not itself a delete verb, whether or
    # not a `powershell` prefix precedes it.
    (r'\|\s*' + _PS_DELETE_VERB + r'(?![\w-])[^\n;|&]*\s(?:' + _PS_RECURSE + r'|' + _PS_FORCE + r')', "PowerShell destructive delete (alias after pipe)"),
    # Bare cmd builtins with /s (recurse) or /q (quiet); plain `del file.txt` is covered only by the prefixed rule.
    (r'\b(?:del|erase|rd|rmdir)\s+(?:/[a-z]\s+)*/[sq]\b', "Windows destructive delete (recursive/quiet switch)"),
    # Remote content piped to Invoke-Expression — PowerShell's `curl | sh`.
    (r'\b(?:iwr|invoke-webrequest|invoke-restmethod|irm|curl|wget)\b[^\n]*\|\s*(?:iex|invoke-expression)\b', "pipe remote content to PowerShell (iwr | iex)"),
    (r'\b(?:iex|invoke-expression)\s*\(\s*(?:iwr|invoke-webrequest|invoke-restmethod|irm)\b', "execute remote content via Invoke-Expression"),
    # Force process kills — Windows analogue of pkill -9.
    (r'\btaskkill\b[^\n]*\s/f\b', "force kill processes (taskkill /F)"),
    (r'\bstop-process\b[^\n]*\s' + _PS_FORCE_ONLY_F, "force kill processes (Stop-Process -Force)"),
    # Volume/disk destruction — Windows analogue of mkfs / dd.
    (r'\bformat-volume\b', "format filesystem (Format-Volume)"),
    (r'\bclear-disk\b', "wipe disk (Clear-Disk)"),
    (r'\bdiskpart\b', "disk partitioning (diskpart)"),
    (r'\bformat(?:\.com)?\s+[a-z]:', "format drive (format.com)"),
    (r'\bcipher\s+/w\b', "wipe free space (cipher /w)"),
    # ACL destruction — Windows analogue of chmod 777.
    (r'\bicacls\b[^\n]*\s/grant\b[^\n]*\b(?:everyone|todos|jeder|tout\s+le\s+monde|\*s-1-1-0)\b', "grant Everyone access (icacls)"),
    (r'\bicacls\b[^\n]*\s/reset\b', "reset ACLs recursively (icacls /reset)"),
    # Backup/recovery destruction — classic ransomware prep.
    (r'\bvssadmin\b[^\n]*\bdelete\s+shadows\b', "delete volume shadow copies (vssadmin)"),
    # WMIC twin of the vssadmin rule — same shadow-copy destruction, older spelling. Not compiled:
    # DANGEROUS_PATTERNS_COMPILED swaps in WmicShadowDeleteMatcher (approval/detection/wmic.py), which checks each
    # command-position word (wrappers, full paths, cmd /c, pwsh) instead of an unanchored regex over the whole line.
    (r'wmic shadowcopy delete', _WMIC_SHADOW_DELETE_DESCRIPTION),
    (r'\bwmic(?:\.exe)?\b[^\n]*\bprocess\s+call\s+create\b', "spawn process via wmic"),
    (r'\bwbadmin\b[^\n]*\bdelete\b', "delete backups (wbadmin)"),
    (r'\bbcdedit\b[^\n]*\s/set\b', "modify boot configuration (bcdedit /set)"),
    # Registry deletion with force flag.
    (r'\breg(?:\.exe)?\s+delete\b', "registry delete (reg delete)"),
    (r'\bremove-itemproperty\b[^\n]*\s' + _PS_FORCE, "registry value delete (Remove-ItemProperty -Force)"),
    # Registry writes persist past the session (Run keys, HKCU\Environment, policies), so they prompt
    # like the deletes above; the read verbs (`reg query`/`export`, Get-ItemProperty) stay quiet.
    # `\s+` after setx keeps a shell assignment (`setx=1`) out.
    (r'\breg(?:\.exe)?\s+(?:add|import|copy|restore|load|unload)\b', "registry write (reg add/import/copy/restore/load/unload)"),
    (r'\bregedit(?:\.exe)?\s+[/-]s\b', "registry write (regedit /s silent .reg import)"),
    # The short aliases are common words, so they only count when aimed at a registry provider path,
    # which may sit after any other parameter (`-Force`, `-Name`, `-LiteralPath`, `-Path:`) within the
    # same segment. The scan stops at the next verb token so a run of `si si si ...` stays linear.
    (r'(?<![\w.])' + _REG_WRITE_VERB + r'\s(?:(?!(?<![\w.])' + _REG_WRITE_VERB + r'\s)[^\n;|&])*?(?:hk(?:cu|lm|cr|u|cc):|registry::)', "registry write (sp/ni/Set-Item/New-Item on a registry path)"),
    (r'\bsetx(?:\.exe)?\s+[^\s;&|]', "registry write (setx persistent environment variable)"),
    (r'\b(?:set|new)-itemproperty\b', "registry value write (Set-ItemProperty / New-ItemProperty)"),
    # Windows service/system stop — analogue of systemctl stop.
    (r'\bstop-service\b[^\n]*\s' + _PS_FORCE_ONLY_F, "force stop service (Stop-Service -Force)"),
    (r'\bsc(?:\.exe)?\s+(?:stop|delete)\b', "stop/delete service (sc)"),
    # Windows-form credential paths; the POSIX ~/.ssh patterns never match drive-letter or backslash spellings.
    (r'\busers[\\/][^\\/\s]+[\\/]\.ssh\b', "access to SSH keys (Windows path)"),
    (r'\bappdata[\\/](?:local|roaming)[\\/]hermes[^\n]*\.env\b', "access to Hermes secrets (Windows path)"),
    # ── end of Windows tier
    (r'\bchmod\s+(-[^\s]*\s+)*(777|666|o\+[rwx]*w|a\+[rwx]*w)\b', "world/other-writable permissions"),
    (r'\bchmod\s+--recursive\b.*(777|666|o\+[rwx]*w|a\+[rwx]*w)', "recursive world/other-writable (long flag)"),
    (r'\bchown\s+(-[^\s]*)?R\s+root', "recursive chown to root"),
    (r'\bchown\s+--recur[a-z]*\b.*root', "recursive chown to root (long flag)"),
    # _CMDPOS-anchored like the hardline twins: quoted prose mentioning mkfs/dd must not require approval to echo.
    # See #93392.
    (_CMDPOS + r'mkfs\b', "format filesystem"),
    (_CMDPOS + r'dd\s+.*if=', "disk copy"),
    (r'>\s*/dev/sd', "write to block device"),
    (r'\bDROP\s+(TABLE|DATABASE)\b', "SQL DROP"),
    # Only a WHERE in the DELETE's own statement text clears it: the lookahead stops at a newline
    # (under DOTALL a WHERE on the *next* line would otherwise count), a statement or shell
    # separator (; & |), a redirection (< >), a comment start (-- /* #), and any quote or dollar-quote
    # opener, so a WHERE inside a comment, literal, identifier, later statement, redirect target or
    # later shell command cannot.
    # Bare $VAR / ${VAR} stay transparent so templated table names still clear. Tag chars mirror
    # PostgreSQL's scan.l dolq_cont ([A-Za-z\200-\377_0-9]): any non-ASCII char, so $é$ opens a quote.
    (r'\bDELETE\s+FROM\b(?!(?:(?!--|/\*)(?:[^\n;&|#<>\'"`$]|\$(?![A-Za-z_0-9\x80-\U0010ffff]*\$)))*\bWHERE\b)',
     "SQL DELETE without WHERE"),
    (r'\bTRUNCATE\s+(TABLE)?\s*\w', "SQL TRUNCATE"),
    (rf'>\s*{_SYSTEM_CONFIG_PATH}', "overwrite system config"),
    (r'\bsystemctl\s+(-[^\s]+\s+)*(stop|restart|disable|mask)\b', "stop/restart system service"),
    (r'\bkill\s+-9\s+-1\b', "kill all processes"),
    (r'\bpkill\s+-9\b', "force kill processes"),
    # killall with SIGKILL (-9 / -KILL / -s KILL / -SIGKILL) and `killall -r <regex>` broad sweeps
    # that can wipe unrelated processes.
    (r'\bkillall\s+(-[^\s]*\s+)*-(9|KILL|SIGKILL)\b', "force kill processes (killall -KILL)"),
    (r'\bkillall\s+(-[^\s]*\s+)*-s\s+(KILL|SIGKILL|9)\b', "force kill processes (killall -s KILL)"),
    (r'\bkillall\s+(-[^\s]*\s+)*-r\b', "kill processes by regex (killall -r)"),
    (r':\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:', "fork bomb"),
    # Shell -c is parsed structurally by _execution_flag_findings(); a regex searching a dash-token
    # for "c" also matched --norc/--rcfile/--restricted.
    # Not compiled: DANGEROUS_PATTERNS_COMPILED swaps in _PipeRemoteToShellMatcher for this description;
    # the string only feeds the legacy approval-key alias below, so editing it changes no verdict.
    (rf'\b(curl|wget)\b.*(?:\|&?\s*{_PIPE_WRAPPERS_RE}|>\(\s*){_PIPE_SHELL_TOKEN_RE}', "pipe remote content to shell"),
    (rf'(?<![\w.-])(?:{_SHELL_NAMES_RE})\s+<\s*<?\s*\(\s*(curl|wget)\b', "execute remote script via process substitution"),
    (_CMDPOS + r'(?:source|\.)\s+<\s*\(\s*(curl|wget)\b', "execute remote script via process substitution"),
    # eval/source/. $(curl ...) — equivalent to piping remote content to a shell.
    (r'(?:\beval\b|\bsource\b|\.)\s*["\']?(?:\$\(\s*|`\s*)(?:curl|wget)\b', "execute remote content via command substitution"),
    # Not compiled: DANGEROUS_PATTERNS_COMPILED swaps in DownloadThenRunMatcher (linear two-step
    # match, approval/detection/fetch_exec.py); the string only feeds the legacy approval-key alias.
    (r'\b(?:curl|wget)\b.*(?:\s-[a-z]*o|--output|>).*(?:;|&&|\|\||\n)',
     _DOWNLOAD_THEN_RUN_DESCRIPTION),
    # Reverse shells (parity with Skills Guard's network rows). Not compiled: DANGEROUS_PATTERNS_COMPILED swaps in
    # _DevSocketRedirectMatcher, which dequotes the redirect operand; nc/socat are command-position anchored; a glued `<`/`>` redirect still ends the command word.
    (r'[<>]&?\s*/dev/(?:tcp|udp)/', _DEV_TCP_REDIRECT_DESCRIPTION),
    # The flag may be quoted (`nc "-e" sh h 1` still passes -e); a whitespace-led `#` starts a shell comment, so
    # the span stops there and `nc -z h 80 # -e note` stays quiet. The flag is case-sensitive (`-C` is CRLF).
    # An `&` stays in the span only inside a redirect (`2>&1`, `<&0`, `&>x`); a background `&` ends it.
    (_CMDPOS + r'(?:\S*/)?(?:nc|ncat|netcat)(?:\.\w+)?(?=[\s<>]|&>)(?:[^\n;&|#]|(?<!\s)#|(?<=[<>])&|(?<![<>])&(?=>))*\s["\']?(?:(?-i:-[a-zA-Z]*[ec])\b|--(?:sh-)?exec\b)',
     "reverse shell via netcat -e/-c"),
    (_CMDPOS + r'(?:\S*/)?socat(?:\.\w+)?(?=[\s<>]|&>)(?:[^\n;&|#]|(?<!\s)#|(?<=[<>])&|(?<![<>])&(?=>))*\b(?:exec|system):', "reverse shell via socat EXEC:/SYSTEM:"),
    # Cloud instance-metadata (IMDS) credential endpoints — deterministic containment-escape
    # detection. On a cloud VM these serve live IAM/service-account credentials to ANY local
    # process with no auth, so a fetch is credential exfiltration unless the operator expects it.
    # The host literals have no other use, so their appearance ANYWHERE in the command (any HTTP
    # client, env assignment, or script argument) is the signal; lookarounds keep other 169.254.x.x
    # link-local addresses and longer dotted strings out. This prompts for approval (legit uses
    # exist on real cloud VMs) — it is NOT a hardline block. Covers the link-local IPv4 endpoint
    # (AWS/Azure/GCP/OpenStack), its AWS IPv6 form fd00:ec2::254, the GCP hostname, and Alibaba
    # Cloud's 100.100.100.200.
    (r'(?<![\d.])(?:169\.254\.169\.254|100\.100\.100\.200)(?![\d.])'
     r'|(?<![\w.-])metadata\.google\.internal(?![\w.-])'
     r'|fd00:ec2::254',
     "cloud metadata endpoint access (instance credentials)"),
    # Decode-and-execute: `echo <base64> | base64 -d | bash` carries no dangerous keywords in the
    # raw text yet runs arbitrary commands.
    (rf'\b(base64|base32|base16)\s+(?:-[dD]|--decode)\b.*\|\s*\b(?:{_SHELL_NAMES_RE})\b', "pipe decoded content to shell (possible command obfuscation)"),
    # xxd uses -r for decode, not -d.
    (rf'\bxxd\s+-r\b.*\|\s*\b(?:{_SHELL_NAMES_RE})\b', "pipe xxd-decoded content to shell (possible command obfuscation)"),
    # `echo 'eq -pe v/' | tr 'eqv' 'rmf' | bash` decodes to `rm -rf /`.
    (rf'\becho\b[^|]*\|\s*\btr\b[^|]*\|\s*\b(?:{_SHELL_NAMES_RE})\b', "pipe tr-transformed output to shell (possible command obfuscation)"),
    (rf'\bopenssl\b.*\b(?:base64|enc)\b[^|]*\s+-[dD]\b[^|]*\|\s*\b(?:{_SHELL_NAMES_RE})\b',
     "pipe openssl-decoded content to shell (possible command obfuscation)"),
    # Credential exfiltration: a curl/wget request BODY (not a header — `-H "Authorization: Bearer $KEY"` is
    # ordinary API use) carrying a secret-named variable or a credential file, or a credential file piped into
    # an uploading curl/wget. Flag letters are case-sensitive (-d/-F/-T upload; -D/-f/-t do not).
    (rf'{_UPLOAD_FLAG}(?:[\s=]+|(?=[@"\'$]))(?:"[^"]*(?:{_SECRET_VAR}|{_SECRET_FILE})|\'[^\']*{_SECRET_FILE}'
     rf'|\$\([^)]*{_SECRET_FILE}|\S*?(?:{_SECRET_VAR}|{_SECRET_FILE}))',
     _CREDENTIAL_UPLOAD_DESCRIPTION),
    (rf'{_SECRET_FILE}[^|;&\n]*\|[^;&|\n]*\b(?:curl|wget)\b[^;&|\n]*{_UPLOAD_FLAG}',
     "pipe a credential file into a curl/wget upload (possible exfiltration)"),
    # Invisible / bidirectional Unicode controls make the command the user approves differ from what runs.
    # ZWJ between emoji (family/flag sequences) is ordinary text; variation selectors are checked on the
    # raw command in detect_dangerous_command.
    (rf'[\u200b\u200c\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u180e\U000e0000-\U000e007f]'
     rf'|(?<![{_EMOJI_RANGE}\ufe0f])\u200d|\u200d(?![{_EMOJI_RANGE}])',
     _INVISIBLE_UNICODE_DESCRIPTION),
    (rf'\btee\b.*["\']?{_SENSITIVE_WRITE_TARGET}', "overwrite system file via tee"),
    (rf'>>?\s*["\']?{_SENSITIVE_WRITE_TARGET}', "overwrite system file via redirection"),
    (rf'\btee\b.*["\']?{_PROJECT_SENSITIVE_WRITE_TARGET}["\']?{_WRITE_TARGET_BOUNDARY}', "overwrite project env/config via tee"),
    (rf'>>?\s*["\']?{_PROJECT_SENSITIVE_WRITE_TARGET}["\']?{_WRITE_TARGET_BOUNDARY}', "overwrite project env/config via redirection"),
    (r'\bxargs\s+.*\brm\b', "xargs with rm"),
    # -execdir has the same semantics as -exec (runs in each match's directory).
    (r'\bfind\b.*-exec(?:dir)?\s+(/\S*/)?rm\b', "find -exec/-execdir rm"),
    # Unquoted brace/glob spellings the shell can expand into the flags above at run time
    # (`find . -{delete,print}`, `find . -del*`). Additive: catches these spellings only; approval is
    # still decided from source text, so `$var`/`$(...)`-built words are not covered here. `find` must
    # be the command word and the dynamic word a whitespace-delimited token; both rules are matched
    # against the quote-masked variant (_QUOTE_MASKED_DANGEROUS_DESCRIPTIONS) because a quoted glob
    # (`find . -name 'log-del*'`) is a literal predicate argument the shell never expands.
    (_CMDPOS + r'find\s[^;|&\n]*(?<!\S)-(?:\{[^}\s]*(?:delete|exec(?:dir)?)[^}\s]*\}|(?:del(?:ete?)?|exec(?:dir)?)[*?\[])',
     "find dynamic shell word may expand to destructive flag"),
    (r'\bfind\b.*-delete\b', "find -delete"),
    # Same for program-bearing read-tool options, which _execution_flag_findings() parses structurally
    # only when the option is spelled literally.
    (r'\b(?:rg|sort|ag|man)\b[^;|&\n]*(?<!\S)--(?:pre|hostname-bin|compress-program|pager|html)(?:\{|[*?\[])',
     "dynamic shell word may expand to arbitrary program execution flag"),
    # Gateway lifecycle: stopping/restarting the gateway kills all running agents. Global flags
    # between `hermes` and `gateway` (`hermes -p ade gateway restart`) are allowed so a profile flag can't slip past.
    (r'\bhermes\s+' + _GLOBAL_FLAGS + r'gateway\s+(stop|restart)\b', "stop/restart hermes gateway (kills running agents)"),
    (r'\bhermes\s+update\b', "hermes update (restarts gateway, kills running agents)"),
    # Docker/Podman daemon redirect — global flags or env that point the CLI at a DIFFERENT (often remote) daemon:
    # `docker -H ssh://prod stop app` looks local but operates on remote infra, so any redirect requires approval
    # regardless of subcommand. The flag must be in global position (before the subcommand) and -H/--host/--context
    # must carry a value, keeping `docker -h` and `docker run -h <hostname>` out. Listed BEFORE the lifecycle rules so
    # a redirected lifecycle command surfaces the more specific reason.
    (r'\bdocker\s+' + _GLOBAL_FLAGS + r'(?:-h|--host)[=\s]+\S+', "docker with remote daemon redirect (-H/--host)"),
    (r'\bdocker\s+' + _GLOBAL_FLAGS + r'(?:-c|--context)[=\s]+\S+', "docker with daemon redirect (--context: alternate daemon)"),
    (r'\bdocker\s+context\s+use\b', "docker context use (switches default daemon for future commands)"),
    (r'\bpodman\s+' + _GLOBAL_FLAGS + r'(?:--url|--connection|--identity)[=\s]+\S+', "podman with remote daemon redirect (--url/--connection/--identity)"),
    (r'\bpodman\s+' + _GLOBAL_FLAGS + r'(?:-r\b|--remote\b)', "podman remote mode (-r/--remote: remote daemon)"),
    (r'\b(?:docker_host|docker_context|container_host|container_connection)=\S+', "docker/podman daemon redirect via environment (DOCKER_HOST/CONTAINER_HOST)"),
    # Container lifecycle (docker.sock mounts let the agent stop/kill containers) always needs
    # consent. Global flags between docker/compose and the verb and the legacy `docker-compose`
    # binary are allowed so a flag can't slip past.
    (r'\bdocker(?:-compose|\s+compose)\s+' + _GLOBAL_FLAGS + r'(restart|stop|kill|down)\b', "docker compose restart/stop/kill/down (container lifecycle)"),
    (r'\bdocker\s+' + _GLOBAL_FLAGS + r'(?:container\s+)?(restart|stop|kill)\b', "docker restart/stop/kill (container lifecycle)"),
    # Removing a container or volume is strictly more destructive than stopping it, and the canonical
    # `container` spelling and the prunes (every stopped container, unused volume/image data) are the same
    # verbs (#132483). `docker image rm`/`rmi`/`network rm` stay ungated: a pull or a recreate restores them.
    (r'\b(?:docker|podman)\s+' + _GLOBAL_FLAGS + r'(?:rm|container\s+(?:rm|remove))\b', "docker/podman rm (container destruction)"),
    (r'\bdocker(?:-compose|\s+compose)\s+' + _GLOBAL_FLAGS + r'rm\b', "docker compose rm (container destruction)"),
    (r'\b(?:docker|podman)\s+' + _GLOBAL_FLAGS + r'volume\s+(?:rm|remove|prune)\b', "docker/podman volume rm/prune (volume data destruction)"),
    (r'\b(?:docker|podman)\s+' + _GLOBAL_FLAGS + r'(?:container\s+prune|system\s+(?:prune|reset))\b', "docker/podman container/system prune, podman system reset (deletes stopped containers and unused data)"),
    # Gateway protection: never start gateway outside systemd management
    (r'gateway\s+run\b.*(&\s*$|&\s*;|\bdisown\b|\bsetsid\b)', "start gateway outside systemd (use 'systemctl --user restart hermes-gateway')"),
    (r'\bnohup\b.*gateway\s+run\b', "start gateway outside systemd (use 'systemctl --user restart hermes-gateway')"),
    # Self-termination protection: prevent agent from killing its own process
    (r'\b(pkill|killall)\b.*\b(hermes|gateway|cli\.py)\b', "kill hermes/gateway process (self-termination)"),
    # Self-termination via kill + $(pgrep/pidof): the substitution is opaque to the name-based
    # pattern above, so catch the structural form.
    (r'\bkill\b.*\$\(\s*(pgrep|pidof)\b', "kill process via pgrep/pidof expansion (self-termination)"),
    (r'\bkill\b.*`\s*(pgrep|pidof)\b', "kill process via backtick pgrep/pidof expansion (self-termination)"),
    # launchctl-driven gateway stop/restart on macOS (label `ai.hermes.gateway`). Two independent lookaheads, NOT a
    # sequential match: a for-loop building the label from a list defined EARLIER (`for item in 'ai.hermes...'; do
    # launchctl bootout "$label"`) never has "hermes" after the verb, and that slipped past and restarted 4 gateways
    # with zero approval. Erring broad is correct for an approval gate: an extra prompt is cheap.
    # Anchor whole-input lookaheads: re.search otherwise rescans every suffix of
    # long non-matching commands, holding the GIL and starving Gateway threads.
    (r'\A(?=[\s\S]*\blaunchctl\s+(?:stop|kickstart|bootout|unload|kill|disable|remove)\b)(?=[\s\S]*\b(?:hermes|ai\.hermes)\b)', "stop/restart hermes launchd service (kills running agents)"),
    (rf'\b(cp|mv|install)\b.*\s{_SYSTEM_CONFIG_PATH}', "copy/move file into system config path"),
    (rf'\b(cp|mv|install)\b.*\s["\']?{_PROJECT_SENSITIVE_WRITE_TARGET}["\']?{_COMMAND_TAIL}', "overwrite project env/config file"),
    # cp/mv/install OVERWRITING a credential/SSH/shell-rc/Hermes file (key implant, login-time
    # injection) — pairs the tee/redirection coverage. Anchored to the command tail so only the
    # DESTINATION fires; reading OUT of a sensitive path (`cp ~/.ssh/config /tmp/x`) stays safe.
    # The trailing `[^\s"\']*` consumes the rest of the destination filename.
    # The tee/redirection patterns above already gate _SENSITIVE_WRITE_TARGET (~/.ssh/*,
    # ~/.netrc/.pgpass/.npmrc/.pypirc, shell rc files, ~/.hermes/config.yaml/.env), but cp/mv/install was
    # only paired for /etc and project-relative env/config — so `cp evil ~/.ssh/authorized_keys` (key
    # implant), `cp creds ~/.netrc`, and `cp evil ~/.bashrc` (login-time command injection) slipped through
    # with auto-approve. Same unpaired-door rationale as #14639 / the sed-tee-redirect pairing on these
    # targets. `authorized_keys` after the `~/.ssh/` fragment).
    (rf'\b(cp|mv|install)\b.*\s["\']?{_SENSITIVE_WRITE_TARGET}[^\s"\']*["\']?{_COMMAND_TAIL}', "copy/move file into sensitive credential/SSH/shell-rc path"),
    # touch/mkdir create, and ln plants a pointer at, the same destinations without a gated write verb
    # (`mkdir -p ~/.ssh && touch ~/.ssh/x`, `ln -sf evil ~/.bashrc`), pairing the write_file deny (#85321).
    # Command-position anchored so `ls -ln ~/.ssh` / `grep touch ~/.bashrc` stay out; any touch/mkdir operand
    # counts, but for ln only the destination (last operand) does, so linking OUT of these paths stays safe.
    # `touch -r REF` / `--reference REF` only reads REF (its timestamps), so that operand is not a create target.
    (rf'{_CMDPOS}(?:touch|mkdir)\s(?:[^\n;&|]*\s)?(?:(?<!\s-r\s)(?<!\s--reference\s)|(?<=\s--\s-r\s)|(?<=\s--\s--reference\s))["\']?{_HOME_SENSITIVE_CREATE_TARGET}', "create a file in a sensitive credential/SSH/shell-rc path"),
    # A quoted destination ends at its closing quote: `"$HOME/.bashrc #x"` is one filename. Only .ssh/
    # takes arbitrary child names, so only there may a quoted operand continue past the matched path.
    (rf'{_CMDPOS}ln\s[^\n;&|]*\s(?:"{_SSH_SENSITIVE_PATH}[^"]*+"|\'{_SSH_SENSITIVE_PATH}[^\']*+\''
     rf'|(?P<ln_quote>["\']?){_HOME_SENSITIVE_CREATE_TARGET}[^\s"\'<>;&|)`]*+(?P=ln_quote))'
     r'(?:\s*+\d*+[<>]++&?\s*+[^\s<>;&|)`]*+)*+\s*+(?:[\n;&|)`]|$|(?<=\s)#)',
     "link a file into a sensitive credential/SSH/shell-rc path"),
    # Hermes home / session-store floor (#109367): delete, wipe, move, or overwrite of the home or a
    # protected store. cp/install/rsync only as the destination, so `cp ~/.hermes/state.db /tmp/bak` stays clean.
    (_CMDPOS + rf'(?:rm|unlink|shred|truncate)\b[^;|&\n]*\s["\']?{_HERMES_STORE_PATH}', "delete/move/wipe Hermes home or session store"),
    # mv: a store at any operand (moved away or overwritten), the bare home only as a SOURCE, so
    # moving something INTO the home (`mv /tmp/skill ~/.hermes/`) stays clean.
    (_CMDPOS + rf'mv\b[^;|&\n]*\s["\']?(?:{_HERMES_STORE_FILE}|{_HERMES_HOME_BARE}(?=\s+[^\s;|&<>]))',
     "delete/move/wipe Hermes home or session store"),
    (_CMDPOS + rf'(?:cp|install|rsync)\b[^;|&\n]*\s["\']?{_HERMES_STORE_ROOT}(?=\s*(?:$|[;&|#<>\n]|\d+[<>]))', "overwrite Hermes session/credential store"),
    (_CMDPOS + rf'dd\b[^;|&\n]*\bof=["\']?{_HERMES_STORE_ROOT}', "overwrite Hermes session/credential store"),
    (_CMDPOS + rf'tee\b[^;|&\n]*\s["\']?{_HERMES_STORE_ROOT}', "overwrite Hermes session/credential store"),
    (rf'>[>|]?\s*["\']?{_HERMES_STORE_ROOT}', "overwrite Hermes session/credential store"),
    # sqlite3 writing a Hermes store is keyed on the write verb, not on a missing WHERE (`where 1=1`
    # deletes the same rows), and any heredoc into a store prompts (its SQL sits past the newline).
    (_CMDPOS + rf'sqlite3\b(?=[^\n]*{_HERMES_STORE_FILE})(?=[^\n]*(?:\b(?:delete\s+from|drop\s+\w+'
     r'|update\s+(?:or\s+\w+\s+)?\S+\s+(?:as\s+\S+\s+)?set|insert\s+(?:or\s+\w+\s+)?into|replace\s+into'
     r'|alter\s+table|vacuum(?!\s+(?:\w+\s+)?into))\b|\.restore\b|(?<!<)<<(?!<)))',
     "modify Hermes session store via sqlite3"),
    # In-place edits mutate the file directly, bypassing redirection/tee/cp coverage; gate the same
    # startup/credential files.
    (rf'\bsed\s+-[^\s]*i.*(?:{_USER_SENSITIVE_WRITE_TARGET})[^\s"\']*', "in-place edit of sensitive credential/SSH/shell-rc path"),
    (rf'\bsed\s+--in-place\b.*(?:{_USER_SENSITIVE_WRITE_TARGET})[^\s"\']*', "in-place edit of sensitive credential/SSH/shell-rc path (long flag)"),
    (rf'\b(?:perl|ruby)\b.*(?:^|\s)-[^\s]*i\b.*(?:{_USER_SENSITIVE_WRITE_TARGET})[^\s"\']*', "in-place edit of sensitive credential/SSH/shell-rc path (perl/ruby)"),
    (rf'\bsed\s+-[^\s]*i.*\s{_SYSTEM_CONFIG_PATH}', "in-place edit of system config"),
    (rf'\bsed\s+--in-place\b.*\s{_SYSTEM_CONFIG_PATH}', "in-place edit of system config (long flag)"),
    # sed -i on Hermes config/.env bypasses the redirection/tee rules; pairs the file_tools
    # write_file/patch deny so the terminal side is not an open door.
    # In-place edit of a Hermes-managed security file (~/.hermes/config.yaml or .env). sed -i bypasses the
    # redirection/tee patterns above because it mutates the file directly. See #14639.
    (rf'\bsed\s+-[^\s]*i.*(?:{_HERMES_CONFIG_PATH}|{_HERMES_ENV_PATH})', "in-place edit of Hermes config/env"),
    (rf'\bsed\s+--in-place\b.*(?:{_HERMES_CONFIG_PATH}|{_HERMES_ENV_PATH})', "in-place edit of Hermes config/env (long flag)"),
    # perl/ruby -i: the flag may be its own token after other flags (`-p -i -e`), combined (`-pi`), or carry a backup
    # suffix (`-i.bak`), so match any flag token containing `i` anywhere; `perl -e '...'` (no -i) does not trip.
    # perl -i and ruby -i perform the same in-place mutation as sed -i but are not caught by the -e/-c
    # script-execution pattern above (which targets code evaluation, not file mutation). Pairs the sed -i
    # coverage from #14639.
    (rf'\b(?:perl|ruby)\b.*(?:^|\s)-[^\s]*i\b.*(?:{_HERMES_CONFIG_PATH}|{_HERMES_ENV_PATH})', "in-place edit of Hermes config/env (perl/ruby)"),
    # Interpreter heredocs are handled by _execution_flag_findings(); only shell heredocs stay
    # regex-based. `bash <<'EOF'` runs arbitrary commands without triggering the `bash -c` path.
    (rf'\b(?:{_SHELL_NAMES_RE})\s+<<', "shell execution via heredoc"),
    # Git destructive operations. `git reset --hard` accepts any unambiguous long-flag prefix (--h,
    # --ha, --har): --hard is the only reset mode starting with "h", and `--help` is special-cased
    # by git before mode resolution.
    (rf'{_GIT}reset\s+--h(?:a(?:r(?:d)?)?)?\b', "git reset --hard (destroys uncommitted changes)"),
    # Git force push. The flag search is bounded to the PUSH's own command segment, so a LATER
    # command's `-f` (grep -f, pkill -f) no longer trips the force-push prompt on a plain push.
    # The short form takes git's combined spelling (`-qf`), and the `+refspec` force spelling is a
    # rule of its own; both were force pushes the old single-token `-f` pattern missed. Quotes are
    # NOT a boundary here: the shell strips them before git sees the command, so `git push
    # "--force"` is still a force push.
    (rf'{_GIT_PUSH}{_GIT_PUSH_ARGS}{_GIT_PUSH_ARG_START}--forc[a-z]*\b', "git force push (rewrites remote history)"),
    # `-o` takes the rest of a short-flag cluster as its value (`-ofoo` is push option "foo").
    (rf'{_GIT_PUSH}{_GIT_PUSH_ARGS}{_GIT_PUSH_ARG_START}-(?!-)[a-np-z]*f[a-z]*\b',
     "git force push short flag (rewrites remote history)"),
    # A push option's value (`-o +foo`) is not a refspec; the scan ends on a non-blank so the
    # whole blank run sits between the option and its value (`-o  +foo`).
    (rf'{_GIT_PUSH}{_GIT_PUSH_ARGS}(?<!\s)(?<!\s-o)(?<!\s--push-option)\s+["\']?\+[^\s;&|\n]+',
     "git force push (rewrites remote history)"),
    # `hermes config set` can rewrite the agent's own approval policy (approvals.mode, approvals.deny,
    # command_allowlist) — gate it like the file-tool path so a default empty deny list is not an open door.
    # Anchored to a real INVOCATION: the command must BE `hermes config set <policy key>`. The
    # `\bhermes\b.*\bconfig\b.*\bset\b` form matched that TEXT anywhere in the command, so a plain
    # read of it (`grep -r 'hermes config set' docs/approvals.md`) demanded an approval it has no
    # business demanding. The global-option run uses possessive quantifiers inside an atomic group,
    # so it cannot backtrack exponentially the way a plain nested `*` does.
    (_CMDPOS + _HERMES_CONFIG_SET_APPROVAL_POLICY,
     "hermes config set approval settings"),
    (rf'{_GIT}clean\s+-[^\s]*f', "git clean with force (deletes untracked files)"),
    # `-D` = `-d --force`: only the capital short flag is force-delete, so the group opts out of
    # the module-wide re.IGNORECASE and relies on _lower_preserving_flags keeping dash-prefixed
    # tokens' case in the detection input (every other pattern matches case-insensitively and is
    # unaffected). The safe merged-only -d / --delete stays ungated by design — git itself refuses
    # to delete a branch that is not fully merged.
    (rf'{_GIT}branch\s+(?-i:-D)\b', "git branch force delete"),
    # `-D` = `-d --force`; the long spellings are different tokens, so match delete+force in either order, bounded to
    # one command segment (no `;`/`|`/`&`/newline) so an unrelated later command isn't contaminated.
    (rf'{_GIT}branch\b[^;|&\n]*?(?:-d\b|--delete\b)[^;|&\n]*?(?:-f\b|--force\b)', "git branch force delete (long flags)"),
    (rf'{_GIT}branch\b[^;|&\n]*?(?:-f\b|--force\b)[^;|&\n]*?(?:-d\b|--delete\b)', "git branch force delete (long flags, force-first)"),
    # chmod +x then immediate run: the script content may hold dangerous commands individual patterns miss.
    (r'\bchmod\s+\+x\b.*[;&|]+\s*\./', "chmod +x followed by immediate execution"),
    # Sudo stdin/askpass/shell/list-privs flags. The agent has no TTY, so sudo invocations that succeed
    # non-interactively read the password from stdin (-S) or askpass (-A); -s (shell) and -a (list) are gated as
    # privilege chains (read SUDO_PASSWORD from .env -> sudo -S -s). Plain `sudo cmd` is TTY-bound and excluded. Input
    # is lowercased, so S/s and A/a collapse. Lazy `[^;|&\n]*?` allows flag args without spanning separators. sudo
    # resolves unambiguous long-flag prefixes: `--stdin` is the only long option starting with "st", `--askpass` the
    # only one starting with "a".
    (r'\bsudo\b[^;|&\n]*?\s+(?:-s\b|--st[a-z]*\b|-a\b|--a[a-z]*\b)', "sudo with privilege flag (stdin/askpass/shell/list)"),
    # Combined short-flag form (-nS, -sa, -las).
    (r'\bsudo\b[^;|&\n]*?\s+-[a-z]*[sa][a-z]*\b', "sudo with combined-flag privilege escalation"),
    # Package-manager uninstall commands can remove installed software outside
    # the current project (notably `npm uninstall -g`). Treat their destructive
    # subcommands like other state-removing operations while leaving installs
    # and updates alone.
    # _CMDPOS-anchored (quoted prose like `git commit -m "npm uninstall docs"` is data); the
    # option group also swallows one operand (`--prefix DIR`, `--proxy URL`, `--cwd DIR`).
    (_CMDPOS + r'npm\s+' + _PKG_OPTS + r'(?:uninstall|unlink|remove|rm|r|un)\b', "package manager uninstall"),
    (_CMDPOS + r'pnpm\s+' + _PKG_OPTS + r'(?:uninstall|remove|rm|un)\b', "package manager uninstall"),
    (_CMDPOS + r'yarn\s+' + _PKG_OPTS + r'(?:global\s+)?(?:uninstall|remove)\b', "package manager uninstall"),
    (_CMDPOS + r'pip(?:3)?\s+' + _PKG_OPTS + r'uninstall\b', "package manager uninstall"),
    (_CMDPOS + r'brew\s+' + _PKG_OPTS + r'(?:uninstall|remove|rm)\b', "package manager uninstall"),
    # The hardline floor guards this machine only; powering off another one over ssh prompts. Not compiled:
    # SshRemotePowerMatcher (approval/detection/remote_power.py) runs the local power rules on the remote command.
    (r'ssh host poweroff', _SSH_REMOTE_POWER_DESCRIPTION),
]


_PIPE_REMOTE_TO_SHELL_DESCRIPTION = "pipe remote content to shell"
_CUSTOM_MATCHERS = {
    _PIPE_REMOTE_TO_SHELL_DESCRIPTION: _PipeRemoteToShellMatcher,
    _WMIC_SHADOW_DELETE_DESCRIPTION: WmicShadowDeleteMatcher,
    _SSH_REMOTE_POWER_DESCRIPTION: SshRemotePowerMatcher,
    _DEV_TCP_REDIRECT_DESCRIPTION: _DevSocketRedirectMatcher,
    _DOWNLOAD_THEN_RUN_DESCRIPTION: lambda: DownloadThenRunMatcher(_SHELL_NAMES_RE),
}
DANGEROUS_PATTERNS_COMPILED = [
    (_CUSTOM_MATCHERS[d]() if d in _CUSTOM_MATCHERS else re.compile(p, _RE_FLAGS), d)
    for p, d in DANGEROUS_PATTERNS
]
# Dynamic-word rules look for glob/brace characters, which are ordinary data inside quotes
# (`find . -name 'log-del*'`), so they scan the quote-masked variant like the positionless hardline rules.
_QUOTE_MASKED_DANGEROUS_DESCRIPTIONS = frozenset({
    "find dynamic shell word may expand to destructive flag",
    "dynamic shell word may expand to arbitrary program execution flag", _DOWNLOAD_THEN_RUN_DESCRIPTION,
})
# A quoted `| ri -r` is prose (`Write-Host "run gci | ri -r"`), unless an unquoted launcher runs the
# quoted text as a script: `ssh host "gci | ri -r"`, `cmd /c "..."`, `iex "..."`, `echo "..." | pwsh -`.
_PS_PIPE_ALIAS_DESCRIPTION = "PowerShell destructive delete (alias after pipe)"
_PS_QUOTED_SCRIPT_LAUNCHERS = frozenset({
    "ssh", "iex", "invoke-expression", "invoke-command", "icm", "pwsh", "powershell", "wsl", "runas",
    "start-process", "start-job", "saps", "cmd", *_SHELL_CARRIER_NAMES,
})

# Content-level rules (ported from tirith in #133832, where they were separate findings with their own
# keys). They describe WHAT the command carries rather than which verb runs it, so a command that also
# matches one of them needs consent for it even when its first, verb-level rule is already approved.
_CONTENT_RULE_DESCRIPTIONS = frozenset({
    "upload a secret or credential file via curl/wget (possible exfiltration)",
    "pipe a credential file into a curl/wget upload (possible exfiltration)",
    "invisible or bidirectional Unicode control character (possible obfuscation)",
})

# Descriptions whose blast radius is the OPERATOR's own work rather than anything the session
# owns, so an auxiliary-LLM APPROVE is not consent for them: smart mode asks the human instead of
# consulting the guardian, and the answer covers that one command (no session/always grant).
# Keep this list to actions that destroy state the agent did not create and cannot recreate.
SMART_MANUAL_ONLY_DESCRIPTIONS = frozenset({OSASCRIPT_RISKY_DESCRIPTION, OSASCRIPT_OPAQUE_DESCRIPTION})

# Preserve approvals stored under the removed interpreter regex rules.
_REMOVED_PATTERN_KEY_ALIASES = {
    "script execution via -e/-c flag": "(python[23]?|perl|ruby|node)\\s+-[ec]\\s+",
    "script execution via heredoc": "(python[23]?|perl|ruby|node)\\s+<<",
}
# description <-> legacy regex-derived key (the old approval key, kept for backwards compatibility
# with stored allowlist/session entries), both ways.
_PATTERN_KEY_ALIASES: dict[str, set[str]] = {}
for _canonical_key, _legacy_key in [
    (d, p.split(r'\b')[1] if r'\b' in p else p[:20]) for p, d in ((p.replace(_GIT, r'\bgit\s+'), d) for p, d in DANGEROUS_PATTERNS)
] + list(_REMOVED_PATTERN_KEY_ALIASES.items()):
    _PATTERN_KEY_ALIASES.setdefault(_canonical_key, set()).update({_canonical_key, _legacy_key})
    _PATTERN_KEY_ALIASES.setdefault(_legacy_key, set()).update({_legacy_key, _canonical_key})

# Regex edits change a pattern's regex-derived legacy key; keep each pre-change spelling resolvable so
# approvals stored under it still match: (?-i:-D) scoping, the optional drive letter (#38964), and
# `git reset --hard` accepting abbreviated `--h`/`--ha`/`--har`.
for _canonical_key, _old_key in [
    ("git branch force delete", r"git\s+branch\s+-D"),
    ("delete in root path", r"rm\s+(-[^\s]*\s+)*/"),
    ("git reset --hard (destroys uncommitted changes)", r"git\s+reset\s+--hard"),
]:
    _PATTERN_KEY_ALIASES.setdefault(_canonical_key, set()).add(_old_key)
    _PATTERN_KEY_ALIASES.setdefault(_old_key, set()).add(_canonical_key)


def _approval_key_aliases(pattern_key: str) -> set[str]:
    """All approval keys for this pattern: the description plus the historical regex-derived key
    older allowlist/session entries may still use."""
    return _PATTERN_KEY_ALIASES.get(pattern_key, {pattern_key})
