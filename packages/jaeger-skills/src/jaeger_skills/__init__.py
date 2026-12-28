"""jaeger-skills — Standalone skill frontmatter, security scanner, AST audit, linter & 3-way merge."""

from . import importer, skill_linter, skill_sandbox_probe, skills_ast_audit, skills_guard
from .dedupe import (
    canonicalize_learned_slug,
    canonicalize_learned_tokens,
    find_near_duplicate_learned_skill,
    merge_learned_skill_markdown,
    retitle_skill_markdown,
)
from .importer import (
    KNOWN_AGENT_SOURCES,
    AgentImportReport,
    ImportPlanItem,
    discover_external_agents,
    import_external_agent,
)
from .index import (
    SkillIndexEntry,
    build_skills_index_prompt,
    discover_safe_skill_entries,
    is_boilerplate_auto_skill,
    validate_procedural_skill_draft,
)
from .merge import MergedText, merge_skill_markdown, merge_text
from .retrieval import (
    SkillMatch,
    SkillRetrievalResult,
    discover_skill_references,
    format_relevant_skills_hint,
    is_skill_disabled,
    normalize_skill_exclusions,
    load_skill_reference,
    retrieve_relevant_skills,
)
from .skill_linter import LintFinding, lint_skill
from .skill_sandbox_probe import (
    SandboxFinding,
    SandboxProbeReport,
    format_sandbox_report,
    sandbox_probe_skill,
)
from .skills_ast_audit import ast_scan_path, format_ast_report
from .skills_guard import (
    SCANNER_VERSION,
    ScanResult,
    format_scan_report,
    scan_skill,
    scan_skill_cached,
    should_allow_install,
)
from .store import (
    MAX_SKILL_BYTES,
    SkillSummary,
    SkillValidationError,
    clean_skill_name,
    parse_frontmatter,
    rank_skills,
    validate_skill_markdown,
)
from .starter_pack import STARTER_SKILLS, ensure_starter_skills
from .workspace import SkillExistsError, SkillStoreError, WorkspaceSkillStore

__all__ = [
    "AgentImportReport",
    "ImportPlanItem",
    "KNOWN_AGENT_SOURCES",
    "LintFinding",
    "MAX_SKILL_BYTES",
    "MergedText",
    "SCANNER_VERSION",
    "STARTER_SKILLS",
    "SandboxFinding",
    "SandboxProbeReport",
    "ScanResult",
    "SkillExistsError",
    "SkillIndexEntry",
    "SkillMatch",
    "SkillRetrievalResult",
    "SkillStoreError",
    "SkillSummary",
    "SkillValidationError",
    "WorkspaceSkillStore",
    "ast_scan_path",
    "build_skills_index_prompt",
    "canonicalize_learned_slug",
    "canonicalize_learned_tokens",
    "clean_skill_name",
    "find_near_duplicate_learned_skill",
    "merge_learned_skill_markdown",
    "retitle_skill_markdown",
    "discover_external_agents",
    "discover_safe_skill_entries",
    "discover_skill_references",
    "ensure_starter_skills",
    "format_ast_report",
    "format_relevant_skills_hint",
    "is_skill_disabled",
    "normalize_skill_exclusions",
    "format_sandbox_report",
    "format_scan_report",
    "import_external_agent",
    "importer",
    "is_boilerplate_auto_skill",
    "lint_skill",
    "load_skill_reference",
    "merge_skill_markdown",
    "merge_text",
    "parse_frontmatter",
    "rank_skills",
    "retrieve_relevant_skills",
    "sandbox_probe_skill",
    "scan_skill",
    "scan_skill_cached",
    "should_allow_install",
    "skill_linter",
    "skill_sandbox_probe",
    "skills_ast_audit",
    "skills_guard",
    "validate_procedural_skill_draft",
    "validate_skill_markdown",
]
