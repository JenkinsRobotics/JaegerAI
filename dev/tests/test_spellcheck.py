"""Unit tests for the local macOS Spelling Coach and preserved 2D Visor face."""
from __future__ import annotations

import pytest

from jaeger_ai.interfaces.nexus import faces, spellcheck


def test_explain_spelling_diff_missing_and_double_letters():
    res = spellcheck.explain_spelling_diff('gitching', 'glitching')
    assert "missing 'l'" in res['tip']
    assert any(seg['kind'] == 'add' and seg['text'] == 'l' for seg in res['segments'])

    dbl = spellcheck.explain_spelling_diff('ocured', 'occurred')
    assert "double 'c'" in dbl['tip'] and "double 'r'" in dbl['tip']


def test_explain_spelling_diff_extra_letters_and_single_letter():
    res = spellcheck.explain_spelling_diff('atrtempt', 'attempt')
    assert "extra 'r'" in res['tip']

    single = spellcheck.explain_spelling_diff('untill', 'until')
    assert "single 'l'" in single['tip']


def test_explain_spelling_diff_transposition_and_substitution():
    swap = spellcheck.explain_spelling_diff('recieve', 'receive')
    assert "swapped 'ie'" in swap['tip']
    assert any(seg['kind'] == 'swap' and seg['text'] == 'ei' for seg in swap['segments'])

    swap2 = spellcheck.explain_spelling_diff('propmt', 'prompt')
    assert "swapped 'pm'" in swap2['tip']

    sub = spellcheck.explain_spelling_diff('charicter', 'character')
    assert "'a' instead of 'i'" in sub['tip']
    assert any(seg['kind'] == 'fix' and seg['text'] == 'a' for seg in sub['segments'])


def test_check_text_skips_code_urls_paths_and_domain_terms():
    sample = (
        "Check https://example.com/atrtempt and `charicter` and /Users/foo/untill.py "
        "and JaegerAI ARES HomeClaw spellCheck web_search"
    )
    res = spellcheck.check_text(sample)
    assert res['ok'] is True
    assert res['issues'] == []


def test_check_text_detects_typos_on_macos():
    res = spellcheck.check_text('fix the charicter untill we seperate the propmt')
    assert res['ok'] is True
    if res['engine'] == 'unavailable':
        pytest.skip('macOS NSSpellChecker unavailable on this platform')
    words = {it['word']: it for it in res['issues']}
    assert 'charicter' in words and 'character' in words['charicter']['suggestions']
    assert 'untill' in words and 'until' in words['untill']['suggestions']
    assert 'seperate' in words and 'separate' in words['seperate']['suggestions']
    assert 'propmt' in words and 'prompt' in words['propmt']['suggestions']


def test_check_text_preserves_browser_offsets_after_non_bmp_characters():
    sample = '🧭 `charicter 🧪` untill 🦾 untill'
    result = spellcheck.check_text(sample)
    if result['engine'] == 'unavailable':
        pytest.skip('macOS NSSpellChecker unavailable on this platform')
    text_utf16 = sample.encode('utf-16-le')
    expected_words = [(18, 24), (28, 34)]
    assert [(issue['start'], issue['end']) for issue in result['issues']] == expected_words
    for issue in result['issues']:
        encoded = text_utf16[2 * issue['start']:2 * issue['end']]
        assert encoded.decode('utf-16-le') == issue['word'] == 'untill'


def test_classic_visor_2d_face_is_preserved_alongside_pillbot_default():
    all_faces = {f['id']: f for f in faces.faces()}
    assert 'jaeger' in all_faces
    assert all_faces['jaeger']['style'].get('renderer') == 'pillbot'
    assert 'visor_2d' in all_faces
    assert all_faces['visor_2d']['style']['eye'] == 'visor'
    assert all_faces['visor_2d']['style']['mouth'] == 'grille'
