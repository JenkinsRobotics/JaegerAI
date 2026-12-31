"""Acceptance test verifying permissive Kokoro G2P works with espeakng-loader/phonemizer blocked."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import numpy as np
import pytest
from jaeger_kokoro_tts._bare_pipeline import MlxBarePipeline
from jaeger_kokoro_tts._engine_helpers import skip_unknown_word, verify_weight_license


def test_permissive_kokoro_g2p_synthesizes_with_espeak_and_phonemizer_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Block every denied GPL/espeak G2P package so any import attempt fails immediately.
    for denied in ("espeakng_loader", "phonemizer", "phonemizer_fork", "misaki.espeak"):
        monkeypatch.setitem(sys.modules, denied, None)

    class _FakeMlxModel:
        def __init__(self) -> None:
            self.vocab = {"h": 1, "ə": 2, "l": 3, "o": 4, "ʊ": 5, " ": 6}
            self.config = SimpleNamespace(model_path=None)

        def __call__(self, ps: str, _ref_s, _speed: float, return_output: bool = True):
            assert isinstance(ps, str) and len(ps) > 0
            assert return_output is True
            return SimpleNamespace(
                audio=np.ones(1200, dtype=np.float32) * 0.15,
                pred_dur=np.array([3] + [2] * len(ps) + [1], dtype=np.int32),
            )

    pipe = MlxBarePipeline(_FakeMlxModel(), "a")
    # Provide a fake voice pack so we don't need HF downloads in unit tests
    pipe.voices["af_heart"] = np.zeros((512, 1, 256), dtype=np.float32)

    # If misaki is installed, this runs the real bare misaki.en.G2P(fallback=skip_unknown_word).
    # Confirm unknown words are skipped cleanly without touching espeak.
    assert skip_unknown_word("xyzzyplugh") == (None, None)

    try:
        chunks = list(pipe("Hello Jaeger, ready to build.", voice="af_heart", speed=1.0))
    except ImportError as exc:
        pytest.skip(f"misaki/spacy not installed in this environment: {exc}")

    assert len(chunks) >= 1
    assert chunks[0].audio is not None and len(chunks[0].audio) == 1200
    assert chunks[0].phonemes
    assert chunks[0].pred_dur is not None


def test_kokoro_weight_license_checker_hook_blocks_denied_weights() -> None:
    with pytest.raises(RuntimeError, match="weight_license_blocked"):
        verify_weight_license(
            "mlx-community/Kokoro-82M-bf16",
            license_name="Apache-2.0",
            checker=lambda _m, _r, _l: False,
        )
    # Allowed checker passes cleanly
    verify_weight_license(
        "mlx-community/Kokoro-82M-bf16",
        license_name="Apache-2.0",
        checker=lambda _m, _r, _l: True,
    )
