# Adapted from Hermes Agent (NousResearch/hermes-agent, MIT): approval/detection/__init__.py
# See THIRD_PARTY_NOTICES.md and licenses/Hermes-Agent-MIT.txt.
"""Modular shell-evasion and dangerous-command detector suite for jaeger-authority."""

from .ansi_c import expand_ansi_c_quotes
from .applescript import OSASCRIPT_OPAQUE_DESCRIPTION, OSASCRIPT_RISKY_DESCRIPTION, classify_osascript
from .env_split import _env_split_payload, _split_env_string
from .fetch_exec import DownloadThenRunMatcher, heredoc_scan_sources
from . import parser_budget
from .parser_budget import ParserBudgetExceeded
from .patterns import (
    detect_content_rule_keys,
    detect_dangerous_command,
    detect_hardline_command,
    hardline_scan_incomplete,
)
from .pipe_launchers import _PIPE_LAUNCHER_VALUE_FLAGS, _PIPE_WRAPPERS_RE, _pipe_launcher_re
from .remote_vcs import detect_remote_writes
from .self_repo_guard import detect_self_repo_git_mutation, get_running_source_root
from .shell_heredoc import (
    heredoc_body_spans,
    mask_heredoc_bodies_for_shell_scan,
    strip_inert_heredoc_bodies,
)
from .sudo_stdin import SUDO_STDIN_DESCRIPTION, check_sudo_stdin_guard
from .suite import (
    DangerousPatternDetector,
    DetectorFinding,
    FetchExecDetector,
    HardlineShellDetector,
    PipeLauncherDetector,
    RemoteVcsDetector,
    SelfRepoGuardDetector,
    Severity,
    ShellDetector,
    ShellDetectorSuite,
    SudoStdinDetector,
    VariationSelectorDetector,
    default_evasion_suite,
)
from .variation_selectors import _HIDDEN_VARIATION_SELECTOR_RE

__all__ = [
    "DangerousPatternDetector",
    "DetectorFinding",
    "DownloadThenRunMatcher",
    "FetchExecDetector",
    "HardlineShellDetector",
    "PipeLauncherDetector",
    "OSASCRIPT_OPAQUE_DESCRIPTION",
    "OSASCRIPT_RISKY_DESCRIPTION",
    "ParserBudgetExceeded",
    "RemoteVcsDetector",
    "SUDO_STDIN_DESCRIPTION",
    "SelfRepoGuardDetector",
    "Severity",
    "ShellDetector",
    "ShellDetectorSuite",
    "SudoStdinDetector",
    "VariationSelectorDetector",
    "check_sudo_stdin_guard",
    "classify_osascript",
    "default_evasion_suite",
    "detect_content_rule_keys",
    "detect_dangerous_command",
    "detect_hardline_command",
    "detect_remote_writes",
    "detect_self_repo_git_mutation",
    "expand_ansi_c_quotes",
    "get_running_source_root",
    "hardline_scan_incomplete",
    "heredoc_body_spans",
    "heredoc_scan_sources",
    "mask_heredoc_bodies_for_shell_scan",
    "parser_budget",
    "strip_inert_heredoc_bodies",
]
