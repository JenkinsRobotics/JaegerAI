"""Swappable code editing engines: SearchReplaceEditor (aider) & ApplyPatchEditor (codex + unified diff)."""

from __future__ import annotations

import ast
import difflib
import json
import logging
import os
import re
import tomllib
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from typing import Protocol, runtime_checkable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EditOutcome:
    ok: bool
    strategy: str
    path: str
    message: str
    replacements: int = 0


@runtime_checkable
class EditEngine(Protocol):
    @property
    def name(self) -> str: ...
    def apply(self, path: Path, payload: dict) -> EditOutcome: ...


def _closest_region_hint(original: str, target: str) -> str:
    o_lines = original.splitlines()
    t_lines = [ln.strip() for ln in target.strip("\n").splitlines()]
    span = max(1, len(t_lines))
    want = "\n".join(t_lines)
    best, best_at = 0.0, -1
    for i in range(max(1, len(o_lines) - span + 1)):
        got = "\n".join(ln.strip() for ln in o_lines[i : i + span])
        ratio = difflib.SequenceMatcher(None, want, got).ratio()
        if ratio > best:
            best, best_at = ratio, i
    if best < 0.45 or best_at < 0:
        return ""
    snippet = "\n".join(o_lines[best_at : best_at + min(span, 8)])
    return f"closest match at lines {best_at + 1}-{best_at + span}:\n{snippet}"


def _undouble_python_indent(original: str, target: str, replacement: str, edited: str) -> str:
    """Recover only a single duplicated leading indent with parser evidence."""
    if "\n" in target or "\n" not in replacement or target != target.lstrip():
        return edited
    pos = original.index(target)
    start = original.rfind("\n", 0, pos) + 1
    indent = original[start:pos]
    if not indent or indent.strip(" \t") or not replacement.startswith(indent):
        return edited
    if original[pos + len(target):].partition("\n")[0].strip():
        return edited
    if any(line.strip() and not line.startswith(indent) for line in replacement.splitlines()):
        return edited
    try:
        compile(edited, "<edit>", "exec", dont_inherit=True)
    except IndentationError as exc:
        if exc.msg == "unexpected indent" and exc.lineno == original.count("\n", 0, pos) + 1:
            candidate = edited[:start] + edited[pos:]
            try:
                compile(original, "<original>", "exec", dont_inherit=True)
                compile(candidate, "<candidate>", "exec", dont_inherit=True)
            except (SyntaxError, ValueError, RecursionError, OverflowError):
                return edited
            return candidate
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return edited
    return edited


class SearchReplaceEditor:
    """Cascading fault-tolerant editor (aider pattern): exact -> rstrip -> relative indent."""

    @staticmethod
    def schema() -> dict:
        return {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "target": {
                    "type": "string",
                    "description": "Copy exact text from the file. Include context to make a single match unique.",
                },
                "replacement": {
                    "type": "string",
                    "description": "New text including any unchanged context. Use an empty string to delete the match.",
                },
                "edits": {
                    "type": "array",
                    "description": "Optional list of {target, replacement, replace_all?} edits applied atomically in one call.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "target": {"type": "string"},
                            "replacement": {"type": "string"},
                            "replace_all": {"type": "boolean"},
                        },
                        "required": ["target", "replacement"],
                    },
                },
                "replace_all": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Set true only when every exact occurrence in this file should change. "
                        "For a rename, update the import and its uses together so lint passes."
                    ),
                },
            },
            "required": ["path"],
        }

    @property
    def name(self) -> str:
        return "aider_search_replace"

    def apply(self, path: Path, payload: dict) -> EditOutcome:
        raw_edits = payload.get("edits")
        if isinstance(raw_edits, list) and raw_edits:
            if not path.is_file():
                return EditOutcome(False, self.name, str(path), f"File not found: {path}")
            snapshot = path.read_text(encoding="utf-8")
            total_rep = 0
            for idx, item in enumerate(raw_edits, 1):
                if not isinstance(item, dict):
                    path.write_text(snapshot, encoding="utf-8")
                    return EditOutcome(False, self.name, str(path), f"Edit #{idx} must be an object.")
                res = self.apply(path, item)
                if not res.ok:
                    path.write_text(snapshot, encoding="utf-8")
                    return EditOutcome(False, self.name, str(path), f"Batched edit #{idx} failed: {res.message}")
                total_rep += res.replacements
            return EditOutcome(
                True,
                "batched_exact",
                str(path),
                f"Applied {len(raw_edits)} batched edits ({total_rep} replacements).",
                replacements=total_rep,
            )
        target = ""
        for key in ("target", "old_string", "old_text", "search", "old"):
            val = payload.get(key)
            if val is not None and str(val) != "":
                target = str(val)
                break
        replacement = None
        for key in ("replacement", "new_string", "new_text", "replace", "new"):
            if key in payload and payload.get(key) is not None:
                replacement = str(payload.get(key))
                break
        replace_all = payload.get("replace_all", False)
        if not isinstance(replace_all, bool):
            return EditOutcome(False, self.name, str(path), "Use a boolean for replace_all (true or false).")
        if not target or replacement is None:
            missing = "target" if not target else "replacement"
            return EditOutcome(
                False, self.name, str(path),
                f"Missing {missing}. No edit applied. Read the file, then provide target (exact existing "
                "text without line numbers) and replacement (new text). Use an explicit empty string only to delete.",
            )
        if target == replacement:
            return EditOutcome(False, self.name, str(path), "old and new are identical")
        if not path.is_file():
            return EditOutcome(False, self.name, str(path), f"File not found: {path}")

        original = path.read_text(encoding="utf-8")

        # 1. Exact match (with uniqueness enforcement unless replace_all=True)
        count = original.count(target)
        if count > 0:
            if count > 1 and not replace_all:
                lines = [original.count("\n", 0, m.start()) + 1 for m in re.finditer(re.escape(target), original)]
                return EditOutcome(
                    False,
                    self.name,
                    str(path),
                    f"old text appears {count}× (lines {', '.join(map(str, lines[:8]))}) — not unique. "
                    "Pass a longer unique snippet, or replace_all=true.",
                )
            updated = original.replace(target, replacement) if replace_all else original.replace(target, replacement, 1)
            if count == 1 and path.suffix == ".py":
                repaired = _undouble_python_indent(original, target, replacement, updated)
                if repaired != updated:
                    path.write_text(repaired, encoding="utf-8")
                    return EditOutcome(True, "relative_indent", str(path), "Applied block with one leading indent.", replacements=1)
            path.write_text(updated, encoding="utf-8")
            return EditOutcome(True, "exact", str(path), "Applied exact replacement.", replacements=count if replace_all else 1)

        # 2. Leading/trailing whitespace-tolerant + relative-indent match (aider pattern)
        orig_lines = original.splitlines(keepends=True)
        targ_raw = target.strip("\n").splitlines()
        targ_stripped = [ln.strip() for ln in targ_raw]
        n = len(targ_raw)
        if n > 0 and any(targ_stripped):
            hits = [
                i
                for i in range(len(orig_lines) - n + 1)
                if [orig_lines[j].strip() for j in range(i, i + n)] == targ_stripped
            ]
            if len(hits) == 1 and not replace_all:
                i = hits[0]
                chunk = "".join(orig_lines[i : i + n])
                first_t = next((ln for ln in targ_raw if ln.strip()), "")
                first_f = next((ln for ln in orig_lines[i : i + n] if ln.strip()), "")
                t_indent = first_t[: len(first_t) - len(first_t.lstrip())]
                f_indent = first_f[: len(first_f) - len(first_f.lstrip())]
                rep_lines = replacement.strip("\n").splitlines()
                reindented_lines = []
                for ln in rep_lines:
                    if t_indent and ln.startswith(t_indent):
                        reindented_lines.append(f_indent + ln[len(t_indent) :])
                    elif not t_indent and ln.strip():
                        reindented_lines.append(f_indent + ln)
                    else:
                        reindented_lines.append(ln)
                reindented = "\n".join(reindented_lines)
                if chunk.endswith("\n") and not reindented.endswith("\n"):
                    reindented += "\n"
                updated = "".join(orig_lines[:i]) + reindented + "".join(orig_lines[i + n :])
                path.write_text(updated, encoding="utf-8")
                strategy = "rstrip_lines" if t_indent == f_indent else "relative_indent"
                return EditOutcome(True, strategy, str(path), "Applied whitespace-tolerant replacement.", replacements=1)
            if len(hits) > 1:
                return EditOutcome(
                    False,
                    self.name,
                    str(path),
                    f"old text matches {len(hits)} places ignoring whitespace (lines "
                    f"{', '.join(str(h + 1) for h in hits[:6])}). Include more surrounding lines to make it unique.",
                )

        hint = _closest_region_hint(original, target)
        return EditOutcome(
            False,
            self.name,
            str(path),
            "old text not found in file" + (f"; {hint}" if hint else ". Re-read the file (read_file) and copy the exact lines."),
        )


class ApplyPatchEditor:
    """Structured hunk patch engine (Codex apply-patch + standard unified diff + Aider SEARCH/REPLACE)."""

    @property
    def name(self) -> str:
        return "codex_apply_patch"

    def apply(self, path: Path, payload: dict) -> EditOutcome:
        patch_text = str(payload.get("patch", "")).replace("\r\n", "\n")
        if not patch_text.strip():
            return EditOutcome(False, self.name, str(path), "Empty patch payload.")
        if not path.is_file():
            return EditOutcome(False, self.name, str(path), f"File not found: {path}")

        # Support Aider SEARCH/REPLACE blocks seamlessly
        sr_blocks = re.findall(
            r"<<<<<<< SEARCH\n(.*?)\n=======\n(.*?)\n>>>>>>> REPLACE",
            patch_text,
            flags=re.DOTALL,
        )
        if sr_blocks:
            editor = SearchReplaceEditor()
            applied = 0
            for old_blk, new_blk in sr_blocks:
                out = editor.apply(path, {"target": old_blk, "replacement": new_blk})
                if not out.ok:
                    return EditOutcome(False, self.name, str(path), out.message, replacements=applied)
                applied += 1
            return EditOutcome(True, "search_replace_blocks", str(path), f"Applied {applied} SEARCH/REPLACE block(s).", replacements=applied)

        lines = path.read_text(encoding="utf-8").splitlines()
        hunks: list[list[str]] = []
        current: list[str] = []
        for raw in patch_text.splitlines():
            if raw.startswith(("--- ", "+++ ", "diff --git ", "index ")):
                continue
            if raw.startswith("@@"):
                if current:
                    hunks.append(current)
                    current = []
                continue
            if raw.startswith("\\"):
                continue
            if raw.startswith((" ", "+", "-")):
                current.append(raw)
        if current:
            hunks.append(current)
        if not hunks:
            return EditOutcome(False, self.name, str(path), "No valid patch hunks found.")

        for hunk in hunks:
            old_seq = [ln[1:] for ln in hunk if ln.startswith((" ", "-"))]
            new_seq = [ln[1:] for ln in hunk if ln.startswith((" ", "+"))]
            pos = self._find_sequence(lines, old_seq)
            if pos is None:
                return EditOutcome(False, self.name, str(path), "Patch hunk context did not match.")
            lines = lines[:pos] + new_seq + lines[pos + len(old_seq) :]

        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return EditOutcome(True, "apply_patch", str(path), f"Applied {len(hunks)} patch hunk(s).", replacements=len(hunks))

    @staticmethod
    def _normalize_unicode_punct(text: str) -> str:
        """Tier 4 Codex seek_sequence normalization for typographic quotes/dashes/NBSP."""
        table = str.maketrans({
            "\u2018": "'",
            "\u2019": "'",
            "\u201c": '"',
            "\u201d": '"',
            "\u2013": "-",
            "\u2014": "-",
            "\u2212": "-",
            "\u00a0": " ",
        })
        return text.translate(table).strip()

    @classmethod
    def _find_sequence(cls, haystack: list[str], needle: list[str]) -> int | None:
        if not needle:
            return 0
        n = len(needle)
        # 1. Exact sequence match
        for i in range(len(haystack) - n + 1):
            if haystack[i : i + n] == needle:
                return i
        # 2. Trailing-whitespace match
        r_needle = [s.rstrip() for s in needle]
        for i in range(len(haystack) - n + 1):
            if [s.rstrip() for s in haystack[i : i + n]] == r_needle:
                return i
        # 3. Whitespace-trimmed fallback (codex seek_sequence tier 3)
        trimmed_needle = [s.strip() for s in needle]
        for i in range(len(haystack) - n + 1):
            if [s.strip() for s in haystack[i : i + n]] == trimmed_needle:
                return i
        # 4. Unicode-punctuation-normalized fallback (codex seek_sequence tier 4)
        norm_needle = [cls._normalize_unicode_punct(s) for s in needle]
        for i in range(len(haystack) - n + 1):
            if [cls._normalize_unicode_punct(s) for s in haystack[i : i + n]] == norm_needle:
                return i
        return None


def _is_hard_syntax_error(diag: Any) -> bool:
    code = str(getattr(diag, "code", "") or "").lower()
    msg = str(getattr(diag, "message", "") or "").lower()
    return (
        code in {"syntax-error", "e999", "invalid-syntax", "json-decode-error", "yaml-syntax-error", "toml-decode-error"}
        or "syntaxerror" in msg
        or "syntax error" in msg
        or "invalid syntax" in msg
        or "expected ':'" in msg
        or "unterminated string" in msg
        or "unexpected indent" in msg
        or "indentationerror" in msg
    )


def _stdlib_syntax_errors(path: Path, text: str) -> list[tuple[str, int, str]]:
    """Built-in stdlib syntax gate fallback so missing optional packages can never bypass fail-closed checks."""
    suffix = path.suffix.lower()
    if suffix == ".py":
        try:
            ast.parse(text, filename=str(path))
        except SyntaxError as exc:
            offender = (exc.text or "").strip()
            msg = f"{exc.msg}: {offender!r}" if offender else (exc.msg or "invalid syntax")
            return [("syntax-error", int(exc.lineno or 1), msg)]
        return []
    if suffix == ".json":
        def _reject(token: str) -> Any:
            raise ValueError(f"Invalid strict JSON constant: {token!r}")

        try:
            json.loads(text, parse_constant=_reject)
        except json.JSONDecodeError as exc:
            return [("json-decode-error", int(exc.lineno or 1), exc.msg or "JSON syntax error")]
        except ValueError as exc:
            return [("json-decode-error", 1, str(exc))]
        return []
    if suffix == ".toml":
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            return [("toml-decode-error", 1, str(exc))]
        return []
    return []


def _syntax_signatures(path: Path, text: str) -> list[tuple[str, int, str]]:
    """Return deterministic `(code, 1-based line, message)` syntax diagnostics (never bypasses on ImportError)."""
    try:
        from jaeger_lsp.syntax_gates import check_syntax_text

        return [(d.code, int(d.line), d.message) for d in check_syntax_text(path, text)]
    except ImportError:
        logger.debug("jaeger_lsp.syntax_gates unavailable; using built-in stdlib syntax gate for %s", path)
        return _stdlib_syntax_errors(path, text)


def _line_shift_1based(before_text: str, after_text: str):
    pre_lines = before_text.splitlines() if before_text else []
    post_lines = after_text.splitlines() if after_text else []
    if pre_lines == post_lines:
        return lambda ln: ln
    opcodes = difflib.SequenceMatcher(a=pre_lines, b=post_lines, autojunk=False).get_opcodes()

    def _shift(line_1: int) -> int | None:
        idx = max(0, line_1 - 1)
        for tag, i1, i2, j1, _j2 in opcodes:
            if i1 <= idx < i2:
                return (idx - i1 + j1 + 1) if tag == "equal" else None
            if idx < i1:
                break
        return len(post_lines) if post_lines else None

    return _shift


def newly_introduced_syntax_errors(
    path: Path,
    *,
    before_text: str | None,
    after_text: str,
) -> list[tuple[str, int, str]]:
    """Return syntax errors in `after_text` that were not already the same error in `before_text`.

    Compares diff-shifted `(code, line, message)` signatures rather than raw error counts, so
    replacing one syntax error with a different syntax error is caught fail-closed.
    """
    after_sigs = _syntax_signatures(path, after_text)
    if not after_sigs:
        return []
    if before_text is None:
        return after_sigs
    before_sigs = _syntax_signatures(path, before_text)
    if not before_sigs:
        return after_sigs
    shift = _line_shift_1based(before_text, after_text)
    prior_keys: set[tuple[str, int, str]] = set()
    for code, line, msg in before_sigs:
        new_ln = shift(line)
        if new_ln is not None:
            prior_keys.add((code, new_ln, msg))
    return [sig for sig in after_sigs if sig not in prior_keys]


def _resolve_lsp_owner(explicit_owner: str | None) -> str | None:
    if explicit_owner and str(explicit_owner).strip():
        return str(explicit_owner).strip()
    try:
        from .registry import current_tool_session

        sess = current_tool_session()
        if sess:
            return sess
    except ImportError:
        logger.debug("registry.current_tool_session unavailable during owner lookup")
    try:
        from jaeger_lsp import current_lsp_owner

        return current_lsp_owner()
    except ImportError:
        logger.debug("jaeger_lsp.current_lsp_owner unavailable during owner lookup")
        return None


def _atomic_commit_file(stage_path: Path, target: Path, *, preserve_mode: int | None) -> None:
    if preserve_mode is not None:
        try:
            os.chmod(stage_path, preserve_mode)
        except OSError:
            logger.debug("Could not preserve mode on staged file %s", stage_path, exc_info=True)
    os.replace(stage_path, target)


def lint_guarded_edit(
    path: Path,
    editor: EditEngine,
    payload: dict,
    *,
    workspace: Path | None = None,
    owner: str | None = None,
    use_persistent_lsp: bool = True,
) -> EditOutcome:
    """Apply an edit via pre-commit staged validation, atomic `os.replace`, and 80ms persistent LSP.

    Candidate edits are applied to a sibling temporary file and validated against fail-closed
    syntax gates BEFORE touching `path` on disk. Newly introduced syntax errors (detected by
    diff-shifted `(code, line, message)` signatures, not just counts) are rejected without ever
    modifying `path`. Semantic/lint diagnostics run post-commit through `jaeger_lsp`'s 80ms-grace
    persistent manager with owner-isolated deferred delivery.
    """
    from .diagnostics import diagnose_file

    target = Path(path)
    existed = target.is_file()
    before_text: str | None = target.read_text(encoding="utf-8") if existed else None
    orig_mode: int | None = None
    if existed:
        try:
            orig_mode = target.stat().st_mode & 0o7777
        except OSError:
            orig_mode = None

    target.parent.mkdir(parents=True, exist_ok=True)
    stage_path = target.parent / f".jaeger_stage_{os.getpid()}_{uuid.uuid4().hex[:8]}{target.suffix}"
    try:
        if before_text is not None:
            stage_path.write_text(before_text, encoding="utf-8")
        outcome = editor.apply(stage_path, payload)
        if not outcome.ok:
            msg = outcome.message.replace(str(stage_path), str(target))
            return EditOutcome(False, outcome.strategy, str(target), msg, 0)
        if not stage_path.is_file():
            return EditOutcome(False, outcome.strategy, str(target), f"Editor produced no output for {target}", 0)

        # 1. Pre-commit UTF-8 verification on the staged candidate before touching target on disk.
        try:
            after_text = stage_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return EditOutcome(False, f"{outcome.strategy}_rolled_back", str(target), f"Candidate readback failed: {exc}")

        # 2. Pre-commit fail-closed syntax gate (never touches target on disk when invalid).
        new_syntax = newly_introduced_syntax_errors(target, before_text=before_text, after_text=after_text)
        if new_syntax:
            details = "; ".join(f"L{ln}: {msg}" for _code, ln, msg in new_syntax[:5])
            return EditOutcome(
                ok=False,
                strategy=f"{outcome.strategy}_rolled_back",
                path=str(target),
                message=f"Edit rolled back (rejected before commit) due to syntax error(s): {details}",
                replacements=0,
            )

        # 3. Atomic commit to disk via os.replace (preserving POSIX permissions).
        _atomic_commit_file(stage_path, target, preserve_mode=orig_mode)
    finally:
        if stage_path.exists():
            try:
                stage_path.unlink()
            except OSError:
                logger.debug("Could not unlink staged file %s", stage_path, exc_info=True)

    committed = EditOutcome(True, outcome.strategy, str(target), outcome.message.replace(str(stage_path), str(target)), outcome.replacements)
    effective_owner = _resolve_lsp_owner(owner)

    # 4. Persistent 80ms-grace LSP semantic delta check (never blocks writes on cold start).
    if use_persistent_lsp:
        try:
            from jaeger_lsp import get_lsp_manager

            lsp_out = get_lsp_manager().check_edit(
                target,
                pre_text=before_text,
                post_text=after_text,
                workspace=workspace,
                owner=effective_owner,
            )
            if lsp_out.available and lsp_out.inline:
                lsp_errs = [d for d in lsp_out.diagnostics if d.severity == "error"]
                if not lsp_errs:
                    return committed
                advisory = "; ".join(f"L{d.line}: {d.message}" for d in lsp_errs[:5])
                return EditOutcome(
                    ok=True,
                    strategy=committed.strategy,
                    path=committed.path,
                    message=f"{committed.message} (LSP diagnostics [{lsp_out.server_id}]: {advisory})",
                    replacements=committed.replacements,
                )
            if lsp_out.available and lsp_out.deferred:
                return committed
        except ImportError:
            logger.debug("Optional persistent jaeger_lsp manager unavailable for %s", target)

    # 5. Graceful fallback when no LSP server is installed for this language.
    after_report = diagnose_file(target, workspace=workspace)
    after_errors = [d for d in after_report.diagnostics if d.severity == "error"]
    if not after_errors:
        return committed
    advisory = "; ".join(f"L{d.line}: {d.message}" for d in after_errors[:5])
    return EditOutcome(
        ok=True,
        strategy=committed.strategy,
        path=committed.path,
        message=f"{committed.message} (post-edit diagnostics: {advisory})",
        replacements=committed.replacements,
    )
