"""Bounded, local transcription for owner-recorded Droid chat clips."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_DEFAULT_WAKE_ALIASES = ("jaeger", "jager", "yeager", "yager", "droid", "assistant")

_WHISPER_EXACT_HALLUCINATIONS: frozenset[str] = frozenset({
    "you",
    "bye",
    "bye bye",
    "goodbye",
    "thank you",
    "thanks",
    "thank you for watching",
    "thanks for watching",
    "thank you so much for watching",
    "thanks so much for watching",
    "thank you for listening",
    "thanks for listening",
    "please subscribe",
    "like and subscribe",
    "please like and subscribe",
    "subscribe to the channel",
    "subscribe to my channel",
    "see you next time",
    "see you soon",
    "see you tomorrow",
    "see you in the next video",
    "see you in the next one",
    "mbc news",
    "all rights reserved",
})

_WHISPER_SUBSTRING_HALLUCINATIONS: tuple[str, ...] = (
    "subtitles by",
    "transcribed by",
    "amara.org",
    "captioning by",
    "captioned by",
    "mbc news",
    "all rights reserved",
    "like and subscribe",
    "subscribe to the channel",
    "subscribe to my channel",
    "thank you for watching",
    "thanks for watching",
    "thank you so much for watching",
    "see you in the next video",
)


def is_whisper_hallucination(transcript: str) -> bool:
    """Detect classic Whisper silence/TV/outro hallucinations before they enter chat or Reflexion."""
    raw = (transcript or "").strip()
    if not raw:
        return True
    stripped = raw.replace("[BLANK_AUDIO]", "").strip()
    if not stripped:
        return True
    if re.fullmatch(r"[\[\(\*♪♫♩♬].*[\]\)\*♪♫♩♬]", stripped):
        return True
    norm = re.sub(r"[^\w\s']", " ", stripped.lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm:
        return True
    if norm in _WHISPER_EXACT_HALLUCINATIONS:
        return True
    if any(marker in norm for marker in _WHISPER_SUBSTRING_HALLUCINATIONS):
        return True
    # Reject degenerate repetition loops like "okay okay okay okay" or "yes yes yes"
    words = norm.split()
    if len(words) >= 3:
        counts: dict[str, int] = {}
        for w in words:
            counts[w] = counts.get(w, 0) + 1
        top_count = max(counts.values())
        if top_count >= 3 and (top_count / len(words)) >= 0.75:
            return True
    return False


def _wake_alias_pattern(extra_aliases: tuple[str, ...] = ()) -> str:
    env_raw = os.environ.get("JAEGER_WAKE_ALIASES", "")
    env_aliases = tuple(tok.strip().lower() for tok in env_raw.split(",") if tok.strip())
    merged = []
    for a in (*_DEFAULT_WAKE_ALIASES, *env_aliases, *(x.strip().lower() for x in extra_aliases if x.strip())):
        if a and a not in merged:
            merged.append(a)
    return "|".join(re.escape(a) for a in merged)


def _build_sleep_patterns(extra_aliases: tuple[str, ...] = ()) -> tuple[re.Pattern[str], re.Pattern[str]]:
    aliases = _wake_alias_pattern(extra_aliases)
    wake_prefix = rf"(?:(?:hey|hi|ok|okay)\s+)?(?:(?:{aliases})\s+)?(?:please\s+)?"
    trailing_suffix = rf"(?:\s+(?:now|please|{aliases})){{0,2}}"
    sleep_re = re.compile(
        rf"^{wake_prefix}"
        r"(?:"
        r"go\s+to\s+sleep"
        r"|park\s+(?:the\s+)?camera"
        r"|(?:turn\s+off|shut\s+off|shut\s+down|power\s+down|disable|stop)\s+(?:the\s+)?droid(?:\s+mode)?"
        r"|(?:exit|leave)\s+(?:the\s+)?droid\s+mode"
        r"|(?:turn|shut|power)\s+(?:the\s+)?droid(?:\s+mode)?\s+(?:off|down)"
        r"|droid\s+mode\s+off"
        r"|droid\s+(?:go\s+to\s+)?sleep"
        r")"
        rf"{trailing_suffix}$",
        re.IGNORECASE,
    )
    addressed_re = re.compile(
        r"^(?:(?:hey|hi|ok|okay)\s+)?"
        rf"(?:{aliases})\s+"
        r"(?:please\s+)?"
        r"sleep"
        r"(?:\s+(?:now|please)){0,2}$",
        re.IGNORECASE,
    )
    return sleep_re, addressed_re


def detect_voice_intent(transcript: str, *, extra_aliases: tuple[str, ...] = ()) -> str | None:
    """Detect explicit local Droid voice commands (e.g. privacy sleep) without conversational false triggers."""
    raw = (transcript or "").strip()
    if not raw or "?" in raw:
        return None
    cleaned = re.sub(r"[^\w\s']", " ", raw.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    sleep_re, addressed_re = _build_sleep_patterns(extra_aliases)
    if sleep_re.fullmatch(cleaned) or addressed_re.fullmatch(cleaned):
        return "sleep"
    return None


def transcribe_clip(
    audio: bytes,
    *,
    enroll: bool = False,
    require_speaker_gate: bool = True,
) -> dict[str, str]:
    from .speaker_gate import verify_voice
    try:
        from .sound_gate import background_label
    except Exception:  # noqa: BLE001 - macOS SoundAnalysis framework optional on headless/non-macOS hosts
        background_label = lambda _path: None  # noqa: E731
    ffmpeg = shutil.which("ffmpeg")
    whisper = shutil.which("whisper-cli")
    model = Path(os.environ.get("JAEGER_DROID_WHISPER_MODEL", "~/.whisper/ggml-base.en.bin")).expanduser()
    if not ffmpeg or not whisper or not model.is_file():
        raise RuntimeError("Local Droid voice requires ffmpeg, whisper-cli, and a Whisper model.")
    with tempfile.TemporaryDirectory(prefix="jaeger-droid-voice-") as folder:
        scratch = Path(folder)
        wav = scratch / "clip.wav"
        report = scratch / "transcript"
        try:
            subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "pipe", "-i", "pipe:0",
                 "-t", "20", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)],
                input=audio, capture_output=True, check=True, timeout=10,
            )
            background = background_label(wav)
            if background:
                return {"transcript": "", "notice": f"Background audio detected ({background}). Clip held locally."}
            gate_env = os.environ.get("JAEGER_DROID_SPEAKER_GATE", "1").strip().lower() not in ("0", "false", "no")
            if require_speaker_gate and gate_env:
                decision = verify_voice(wav, enroll)
                if decision:
                    return {"transcript": "", "notice": decision}
            whisper_cmd = [whisper, "-m", str(model), "-f", str(wav), "-nt", "-t", "4", "-ng", "-oj", "-of", str(report)]
            subprocess.run(
                whisper_cmd,
                capture_output=True, check=True, timeout=30,
            )
            segments = json.loads(report.with_suffix(".json").read_text())["transcription"]
            transcript = " ".join(segment["text"].strip() for segment in segments).replace("[BLANK_AUDIO]", "").strip()
            if is_whisper_hallucination(transcript):
                return {"transcript": "", "notice": "Silence or non-speech audio ignored."}
            intent = detect_voice_intent(transcript)
            result: dict[str, str] = {"transcript": transcript}
            if intent:
                result["intent"] = intent
            return result
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            raise RuntimeError("Local speech transcription failed or timed out.") from None
