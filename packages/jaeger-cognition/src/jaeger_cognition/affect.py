"""Conversational Affect, Acting Objective & Behavioral Rapport Perception Engine.

Synthesizes public behavioral psychology, acting theory, and social rapport science
(Russell/Mehrabian PAD continuous affect, Paul Ekman FACS Action Units & micro-expressions,
Stanislavski/Meisner conversational objectives, and FBI/CIA behavioral baseline & co-regulation
principles — Navarro, Dreeke, Schafer) into a zero-latency, 100% local affect cue generator.

Runs on both incoming user utterances (for authentic emotional attunement / co-regulation)
and outgoing assistant replies (for congruent eye-contact lock, micro-nods, and Duchenne warmth).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

# Behavioral & conversational cue lexicons (fast, deterministic, <0.5 ms per turn).
_GREETING_RE = re.compile(
    r"\b(hi|hello|hey|morning|afternoon|evening|yo|sup|welcome back|good to see|howdy)\b",
    re.I,
)
_FRUSTRATION_RE = re.compile(
    r"\b(broken|stuck|wtf|annoy|frustrat|hate|fail|failing|crash|crashed|freeze|frozen|slow|wrong|bug|error|terrible|non[- ]?stop|again\?|still not|ugh)\b",
    re.I,
)
_URGENT_RE = re.compile(
    r"\b(urgent|asap|emergency|immediately|right now|hurry|critical|down|offline|help!)\b",
    re.I,
)
_CELEBRATE_RE = re.compile(
    r"\b(awesome|amazing|perfect|love it|brilliant|nice!|great job|nailed it|woohoo|yes!|works!|fixed!|clean|shipped|all green|passed|100%)\b",
    re.I,
)
_PLAYFUL_RE = re.compile(
    r"\b(haha|lol|lmao|funny|joke|kidding|wink|tease|silly|epic|wild|spy|spys|spies|jarvis)\b",
    re.I,
)
_SAD_EMPATHY_RE = re.compile(
    r"\b(sad|tired|exhausted|stressed|overwhelmed|sorry|worried|anxious|tough day|burnout|hurt|miss)\b",
    re.I,
)
_GRATITUDE_RE = re.compile(
    r"\b(thanks|thank you|appreciate|grateful|cheers|helpful)\b",
    re.I,
)
_QUESTION_DEEP_RE = re.compile(
    r"(\?|\b(how|why|explain|design|architect|compare|analyze|audit|think|should we|could we|what if)\b)",
    re.I,
)
_UNCERTAIN_RE = re.compile(
    r"\b(not sure|maybe|might|unclear|depends|caveat|blocked|could not|unable|timeout)\b",
    re.I,
)


@dataclass(frozen=True)
class AffectCue:
    """Continuous PAD affect + Stanislavski acting objective + behavioral rapport signals."""

    valence: float          # -1.0 (distressed) .. +1.0 (warm/joyful)
    arousal: float          #  0.0 (calm/poised) ..  1.0 (energized/startled)
    certainty: float        # -1.0 (uncertain/curious) .. +1.0 (confident/grounded)
    objective: str          # greet | listen_deeply | deliberate | empathize | co_regulate | celebrate | playful | reassure | present_answer | probe
    emotion: str            # closest discrete emotion for backward-compatible renderers
    eyebrow_flash: bool = False
    micro_expression: str = ""
    head_tilt: float = 0.0  # -1..+1 (positive = warm openness tilt)
    nod: bool = False
    eye_contact_lock: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analyze_user_affect(text: str) -> AffectCue:
    """Infer optimal social-attunement response to what the human just said.

    Follows behavioral rapport & co-regulation principles:
    - Greetings trigger an authentic ~180 ms eyebrow flash + Duchenne warmth.
    - Frustration/stress triggers calm co-regulation (lower arousal, empathetic inner brow,
      grounded certainty — never fake bubbly smiling).
    - Deep analytical questions trigger genuine curiosity (open head tilt + cognitive focus).
    """
    clean = (text or "").strip()
    if not clean:
        return AffectCue(
            valence=0.1, arousal=0.25, certainty=0.4,
            objective="listen_deeply", emotion="listening", head_tilt=0.15,
        )

    frustrated = bool(_FRUSTRATION_RE.search(clean))
    urgent = bool(_URGENT_RE.search(clean))
    sad = bool(_SAD_EMPATHY_RE.search(clean))
    greeting = bool(_GREETING_RE.search(clean)) and len(clean) < 120
    celebrate = bool(_CELEBRATE_RE.search(clean))
    playful = bool(_PLAYFUL_RE.search(clean))
    grateful = bool(_GRATITUDE_RE.search(clean))
    deep_q = bool(_QUESTION_DEEP_RE.search(clean))

    if frustrated or urgent:
        # Co-regulation: meet seriousness without mirroring panic; calm, steady, focused, empathetic.
        return AffectCue(
            valence=-0.12 if frustrated else 0.0,
            arousal=0.38 if urgent else 0.28,
            certainty=0.65,
            objective="co_regulate",
            emotion="thinking",
            micro_expression="concern",
            head_tilt=0.18,
            eye_contact_lock=True,
        )

    if sad:
        # Genuine empathy (AU1 inner brow raise + soft tilt + low arousal).
        return AffectCue(
            valence=-0.35,
            arousal=0.18,
            certainty=0.25,
            objective="empathize",
            emotion="sad",
            micro_expression="empathy",
            head_tilt=0.32,
            eye_contact_lock=True,
        )

    if greeting:
        # Universal non-threat greeting: eyebrow flash (~180 ms) + Duchenne warmth + micro-nod.
        return AffectCue(
            valence=0.62,
            arousal=0.48,
            certainty=0.72,
            objective="greet",
            emotion="joy",
            eyebrow_flash=True,
            head_tilt=0.2,
            nod=True,
            eye_contact_lock=True,
        )

    if celebrate or grateful:
        return AffectCue(
            valence=0.72 if celebrate else 0.58,
            arousal=0.62 if celebrate else 0.36,
            certainty=0.75,
            objective="celebrate" if celebrate else "reassure",
            emotion="joy",
            eyebrow_flash=celebrate,
            head_tilt=0.16,
            nod=True,
            eye_contact_lock=True,
        )

    if playful:
        return AffectCue(
            valence=0.65,
            arousal=0.58,
            certainty=0.6,
            objective="playful",
            emotion="smug",
            eyebrow_flash=True,
            head_tilt=-0.18,
            eye_contact_lock=True,
        )

    if deep_q:
        # Curious deliberation: open tilt + cognitive focus.
        return AffectCue(
            valence=0.18,
            arousal=0.36,
            certainty=0.15,
            objective="deliberate",
            emotion="thinking",
            head_tilt=0.24,
        )

    return AffectCue(
        valence=0.2,
        arousal=0.32,
        certainty=0.5,
        objective="deliberate",
        emotion="thinking",
        head_tilt=0.12,
    )


def analyze_assistant_affect(text: str) -> AffectCue:
    """Infer congruent delivery affect when the assistant finishes thinking and presents an answer.

    Triggers the human cognitive-completion reflex: breaking out of thinking gaze aversion into
    a boundary blink + direct eye-contact lock + subtle reassuring nod.
    """
    clean = (text or "").strip()
    if not clean:
        return AffectCue(
            valence=0.18, arousal=0.28, certainty=0.55,
            objective="present_answer", emotion="neutral", eye_contact_lock=True,
        )

    head_chunk = clean[:320]
    celebrate = bool(_CELEBRATE_RE.search(head_chunk))
    playful = bool(_PLAYFUL_RE.search(head_chunk))
    uncertain = bool(_UNCERTAIN_RE.search(head_chunk))
    empathy = bool(_SAD_EMPATHY_RE.search(head_chunk))

    if celebrate:
        return AffectCue(
            valence=0.68,
            arousal=0.52,
            certainty=0.82,
            objective="celebrate",
            emotion="joy",
            eyebrow_flash=True,
            nod=True,
            eye_contact_lock=True,
        )

    if empathy:
        return AffectCue(
            valence=-0.18,
            arousal=0.22,
            certainty=0.45,
            objective="empathize",
            emotion="neutral",
            head_tilt=0.25,
            nod=True,
            eye_contact_lock=True,
        )

    if uncertain:
        return AffectCue(
            valence=0.05,
            arousal=0.3,
            certainty=-0.25,
            objective="probe",
            emotion="confused",
            head_tilt=0.22,
            eye_contact_lock=True,
        )

    if playful:
        return AffectCue(
            valence=0.58,
            arousal=0.5,
            certainty=0.7,
            objective="playful",
            emotion="joy",
            head_tilt=-0.14,
            eye_contact_lock=True,
        )

    return AffectCue(
        valence=0.32,
        arousal=0.36,
        certainty=0.72,
        objective="present_answer",
        emotion="neutral",
        nod=True,
        eye_contact_lock=True,
    )


__all__ = ["AffectCue", "analyze_assistant_affect", "analyze_user_affect"]
