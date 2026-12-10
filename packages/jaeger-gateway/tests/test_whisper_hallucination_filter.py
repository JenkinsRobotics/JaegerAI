"""Regression tests for Whisper silence/TV hallucination filtering."""

from __future__ import annotations

import pytest

from jaeger_gateway.droid_voice import is_whisper_hallucination


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "[BLANK_AUDIO]",
        "(music playing)",
        "♪ ♪",
        "Thank you for watching!",
        "Thanks for watching.",
        "Thank you so much for watching!",
        "Please like and subscribe.",
        "Subscribe to the channel!",
        "Subtitles by the Amara.org community",
        "Transcribed by https://otter.ai",
        "See you in the next video!",
        "See you next time.",
        "MBC News",
        "All rights reserved.",
        "okay okay okay okay",
        "yes, yes, yes, yes",
        "...",
        "you",
        "Bye.",
    ],
)
def test_whisper_hallucinations_are_rejected(text: str) -> None:
    assert is_whisper_hallucination(text) is True, f"Expected hallucination filter to reject: {text!r}"


@pytest.mark.parametrize(
    "text",
    [
        "Hey Jaeger, check free space on unas.",
        "Go to sleep",
        "What time is it?",
        "Yes, clean the NAS cache now.",
        "Stop",
        "Run the tests",
        "Can you check my unread emails from today?",
        "Thank you for checking the NAS logs.",
    ],
)
def test_legitimate_owner_utterances_pass_filter(text: str) -> None:
    assert is_whisper_hallucination(text) is False, f"False positive on real utterance: {text!r}"
