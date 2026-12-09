"""Local offline Spelling Coach for Nexus chat powered by macOS NSSpellChecker.

Designed to help users *learn* spelling patterns rather than silently auto-replacing words:
for every misspelled word it returns top suggestions, exact letter-diff highlights, and a
short human-friendly coaching tip (e.g. "missing 'l'", "extra 'r'", "swapped 'ie' -> 'ei'").
"""
from __future__ import annotations

from difflib import SequenceMatcher
import re
import threading
from typing import Any

_SPELL_LOCK = threading.Lock()

# Skip URLs, code spans, file paths, slash commands, emails, and code identifiers.
_SKIP_SPAN_RE = re.compile(
    r"```[\s\S]*?```"
    r"|`[^`\n]+`"
    r"|https?://\S+"
    r"|file://\S+"
    r"|\S+@\S+\.\S+"
    r"|(?:~|/|\./)[A-Za-z0-9_.\-/]+"
    r"|(?:^|(?<=\s))/[a-zA-Z][a-zA-Z0-9_-]*"
    r"|(?:^|(?<=\s))@[A-Za-z0-9_.\-]+"
)

# Common domain / platform terms that should never be flagged as typos.
_BUILTIN_KNOWN_WORDS = frozenset({
    'jaeger', 'jaegerai', 'ares', 'webui', 'nexus', 'nexusui', 'tailscale', 'tailnet',
    'ollama', 'kokoro', 'whisper', 'vrm', 'vrma', 'facs', 'pillbot', 'sqlite', 'sqlite3',
    'macos', 'wkwebview', 'pywebview', 'homeclaw', 'jp01', 'github', 'sha256', 'localhost',
    'api', 'cli', 'tui', 'gui', 'json', 'yaml', 'toml', 'css', 'html', 'tsx', 'jsx',
    'mcp', 'tts', 'stt', 'llm', 'llms', 'gpu', 'cpu', 'ram', 'vram', 'ssd', 'nas',
    'ssh', 'http', 'https', 'url', 'urls', 'cron', 'venv', 'pytest', 'vite', 'react',
    'blender', 'droid', 'autodream', 'subagent', 'subagents', 'autocorrect', 'spellcheck',
    'chat', 'webui', 'config', 'configs', 'repo', 'repos', 'diff', 'diffs', 'async',
})


def _match_case(original: str, suggestion: str) -> str:
    if not original or not suggestion:
        return suggestion
    if original.isupper() and len(original) > 1:
        return suggestion.upper()
    if original[0].isupper() and suggestion[0].islower():
        return suggestion[0].upper() + suggestion[1:]
    return suggestion


def explain_spelling_diff(wrong: str, right: str) -> dict[str, Any]:
    """Return a concise learning tip and per-letter highlight segments for `wrong` -> `right`."""
    w_low = wrong.lower()
    r_low = right.lower()
    if not wrong or not right or w_low == r_low:
        return {'tip': 'capitalization', 'segments': [{'text': right, 'kind': 'fix'}]}

    matcher = SequenceMatcher(None, w_low, r_low, autojunk=False)
    opcodes = matcher.get_opcodes()

    # Detect clean single adjacent transposition (e.g. "teh" -> "the", "freind" -> "friend", "propmt" -> "prompt")
    if len(w_low) == len(r_low):
        diffs = [i for i in range(len(w_low)) if w_low[i] != r_low[i]]
        if len(diffs) == 2 and diffs[1] == diffs[0] + 1 and w_low[diffs[0]] == r_low[diffs[1]] and w_low[diffs[1]] == r_low[diffs[0]]:
            i = diffs[0]
            pair_w = w_low[i:i + 2]
            pair_r = right[i:i + 2]
            segments = []
            if i > 0:
                segments.append({'text': right[:i], 'kind': 'same'})
            segments.append({'text': pair_r, 'kind': 'swap'})
            if i + 2 < len(right):
                segments.append({'text': right[i + 2:], 'kind': 'same'})
            return {
                'tip': f"swapped '{pair_w}' → '{pair_r.lower()}'",
                'segments': segments,
            }

    segments: list[dict[str, str]] = []
    hints: list[str] = []

    for tag, i1, i2, j1, j2 in opcodes:
        chunk_r = right[j1:j2]
        chunk_w = w_low[i1:i2]
        chunk_r_low = r_low[j1:j2]

        if tag == 'equal':
            if chunk_r:
                segments.append({'text': chunk_r, 'kind': 'same'})
        elif tag == 'insert':
            segments.append({'text': chunk_r, 'kind': 'add'})
            # Check if this makes a doubled letter (e.g. "ocured" -> "occurred")
            if len(chunk_r_low) == 1 and (
                (j1 > 0 and r_low[j1 - 1] == chunk_r_low)
                or (j2 < len(r_low) and r_low[j2] == chunk_r_low)
            ):
                hints.append(f"double '{chunk_r_low}'")
            else:
                hints.append(f"missing '{chunk_r_low}'")
        elif tag == 'delete':
            # Check if removing a doubled letter (e.g. "untill" -> "until")
            if len(chunk_w) == 1 and (
                (i1 > 0 and w_low[i1 - 1] == chunk_w)
                or (i2 < len(w_low) and w_low[i2] == chunk_w)
            ):
                hints.append(f"single '{chunk_w}' (extra '{chunk_w}')")
            else:
                hints.append(f"extra '{chunk_w}'")
        elif tag == 'replace':
            # Detect transposed pair inside a replace opcode (e.g. "recieve" -> "receive")
            if len(chunk_w) == 2 and len(chunk_r_low) == 2 and chunk_w == chunk_r_low[::-1]:
                segments.append({'text': chunk_r, 'kind': 'swap'})
                hints.append(f"swapped '{chunk_w}' → '{chunk_r_low}'")
            else:
                segments.append({'text': chunk_r, 'kind': 'fix'})
                hints.append(f"'{chunk_r_low}' instead of '{chunk_w}'")

    # Coalesce adjacent segments of the same kind
    merged: list[dict[str, str]] = []
    for seg in segments:
        if merged and merged[-1]['kind'] == seg['kind']:
            merged[-1]['text'] += seg['text']
        else:
            merged.append(seg)

    if not hints:
        tip = 'check spelling'
    elif len(hints) <= 2:
        tip = ', '.join(hints)
    else:
        tip = ', '.join(hints[:2]) + f' (+{len(hints) - 2})'

    return {'tip': tip, 'segments': merged}


def _skipped_ranges(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in _SKIP_SPAN_RE.finditer(text)]


def _in_ranges(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    for r_start, r_end in ranges:
        if start < r_end and end > r_start:
            return True
    return False


def _should_ignore_token(text: str, start: int, end: int, word: str) -> bool:
    if len(word) < 2:
        return True
    low = word.lower()
    if low in _BUILTIN_KNOWN_WORDS:
        return True
    # Ignore ALLCAPS acronyms (e.g. NAS, PAD, FACS, JSON)
    if word.isupper() and len(word) <= 8:
        return True
    # Ignore camelCase / PascalCase code identifiers (e.g. spellCheck, AffectEngine)
    if any(c.isupper() for c in word[1:]):
        return True
    # Ignore words containing digits or underscores
    if any(c.isdigit() or c == '_' for c in word):
        return True
    # Ignore words directly attached to underscores or dots (snake_case or obj.prop)
    if start > 0 and text[start - 1] in ('_', '.', '/', '\\'):
        return True
    if end < len(text) and text[end] in ('_', '/', '\\'):
        return True
    return False


def _get_ns_checker():
    try:
        import AppKit  # type: ignore[import-not-found]
        return AppKit.NSSpellChecker.sharedSpellChecker()
    except Exception:  # noqa: BLE001
        return None


def check_text(text: str, *, language: str = 'en_US', max_issues: int = 8) -> dict[str, Any]:
    """Check `text` with macOS NSSpellChecker and return structured learning hints."""
    clean = str(text or '')
    if not clean.strip():
        return {'ok': True, 'engine': 'macos', 'issues': []}
    if len(clean) > 4000:
        clean = clean[:4000]

    checker = _get_ns_checker()
    if checker is None:
        return {'ok': True, 'engine': 'unavailable', 'issues': []}

    skipped = _skipped_ranges(clean)
    issues: list[dict[str, Any]] = []
    offset = 0
    # NSString and browser text ranges use UTF-16; Python slices use code points.
    utf16_offset = 0
    python_indices = {0: 0}
    for index, char in enumerate(clean, start=1):
        utf16_offset += 2 if ord(char) > 0xFFFF else 1
        python_indices[utf16_offset] = index

    with _SPELL_LOCK:
        while offset < utf16_offset and len(issues) < max_issues:
            rng = checker.checkSpellingOfString_startingAt_language_wrap_inSpellDocumentWithTag_wordCount_(
                clean, offset, language, False, 0, None
            )
            # PyObjC may return (NSRange, wordCount) or NSRange depending on bridge version.
            if isinstance(rng, tuple):
                rng = rng[0]
            loc = int(getattr(rng, 'location', -1))
            length = int(getattr(rng, 'length', 0))
            end = loc + length
            if length <= 0 or loc < offset or end > utf16_offset:
                break
            offset = end

            start_index = python_indices.get(loc)
            end_index = python_indices.get(end)
            if start_index is None or end_index is None or _in_ranges(start_index, end_index, skipped):
                continue

            word = clean[start_index:end_index]
            if _should_ignore_token(clean, start_index, end_index, word):
                continue

            suggestions: list[str] = []
            try:
                corr = checker.correctionForWordRange_inString_language_inSpellDocumentWithTag_(
                    rng, clean, language, 0
                )
                if corr:
                    c_word = _match_case(word, str(corr))
                    if c_word and c_word.lower() != word.lower():
                        suggestions.append(c_word)
            except Exception:  # noqa: BLE001
                pass

            try:
                raw_guesses = checker.guessesForWordRange_inString_language_inSpellDocumentWithTag_(
                    rng, clean, language, 0
                ) or []
            except Exception:  # noqa: BLE001
                raw_guesses = []

            for guess in raw_guesses:
                g = _match_case(word, str(guess))
                if g and g.lower() != word.lower() and g not in suggestions:
                    suggestions.append(g)
                if len(suggestions) >= 3:
                    break

            options = [
                {'word': s, **explain_spelling_diff(word, s)}
                for s in suggestions
            ]
            top = options[0] if options else {
                'tip': 'unrecognized word',
                'segments': [{'text': word, 'kind': 'fix'}],
            }

            issues.append({
                'word': word,
                'start': loc,
                'end': end,
                'suggestions': suggestions,
                'options': options,
                'tip': top['tip'],
                'segments': top['segments'],
            })

    return {'ok': True, 'engine': 'macos', 'issues': issues}


def learn_word(word: str) -> dict[str, Any]:
    """Add `word` to the user's macOS personal dictionary so NSSpellChecker remembers it."""
    clean = str(word or '').strip()
    if not clean or len(clean) > 64 or any(c.isspace() for c in clean):
        raise ValueError('Provide a single word to learn.')
    checker = _get_ns_checker()
    if checker is None:
        return {'ok': False, 'learned': False, 'word': clean, 'engine': 'unavailable'}
    with _SPELL_LOCK:
        checker.learnWord_(clean)
    return {'ok': True, 'learned': True, 'word': clean, 'engine': 'macos'}
