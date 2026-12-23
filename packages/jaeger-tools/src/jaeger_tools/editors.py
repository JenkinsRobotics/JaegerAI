"""Swappable code editing engines: SearchReplaceEditor (aider) & ApplyPatchEditor (codex + unified diff)."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from typing import Protocol, runtime_checkable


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
        replacement = ""
        for key in ("replacement", "new_string", "new_text", "replace", "new"):
            if key in payload and payload.get(key) is not None:
                replacement = str(payload.get(key))
                break
        replace_all = payload.get("replace_all", False)
        if not isinstance(replace_all, bool):
            return EditOutcome(False, self.name, str(path), "Use a boolean for replace_all (true or false).")
        if not target:
            return EditOutcome(False, self.name, str(path), "Empty search target.")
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


def lint_guarded_edit(
    path: Path,
    editor: EditEngine,
    payload: dict,
    *,
    workspace: Path | None = None,
) -> EditOutcome:
    """Apply an edit with fast fail-closed syntax gating and non-reverting semantic diagnostics.

    Hard parse/syntax errors roll back atomically so files are never left syntactically corrupted;
    semantic/lint diagnostics (e.g., temporary undefined names during multi-step refactors) are
    reported in the outcome message without rolling back the edit or double-spawning slow linters.
    """
    from .diagnostics import diagnose_file

    target = Path(path)
    if not target.is_file():
        return editor.apply(target, payload)

    before_text = target.read_text(encoding="utf-8")
    outcome = editor.apply(target, payload)
    if not outcome.ok:
        return outcome

    # Verify UTF-8 persistence integrity on disk.
    try:
        target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        target.write_text(before_text, encoding="utf-8")
        return EditOutcome(False, f"{outcome.strategy}_rolled_back", str(target), f"Post-write readback failed: {exc}")

    after_report = diagnose_file(target, workspace=workspace)
    after_errors = [d for d in after_report.diagnostics if d.severity == "error"]
    if not after_errors:
        return outcome

    syntax_errors = [d for d in after_errors if _is_hard_syntax_error(d)]
    if syntax_errors:
        # Confirm syntax error was newly introduced by comparing fast syntax parse on before_text.
        target.write_text(before_text, encoding="utf-8")
        before_report = diagnose_file(target, workspace=workspace)
        before_syntax_count = sum(1 for d in before_report.diagnostics if d.severity == "error" and _is_hard_syntax_error(d))
        if len(syntax_errors) > before_syntax_count:
            details = "; ".join(f"L{d.line}: {d.message}" for d in syntax_errors[:5])
            return EditOutcome(
                ok=False,
                strategy=f"{outcome.strategy}_rolled_back",
                path=str(target),
                message=f"Edit rolled back due to syntax error(s): {details}",
                replacements=0,
            )
        # Re-apply edit if file already had those syntax errors before.
        outcome = editor.apply(target, payload)
        if not outcome.ok:
            return outcome

    # Report non-syntax diagnostics directly to the model without reverting valid multi-step edits.
    advisory = "; ".join(f"L{d.line}: {d.message}" for d in after_errors[:5])
    return EditOutcome(
        ok=True,
        strategy=outcome.strategy,
        path=outcome.path,
        message=f"{outcome.message} (post-edit diagnostics: {advisory})",
        replacements=outcome.replacements,
    )
