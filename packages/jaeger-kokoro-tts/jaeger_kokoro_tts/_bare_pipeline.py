"""English Kokoro synthesis on bare misaki, with no espeak or phonemizer.

kokoro's KPipeline and mlx-audio's Kokoro pipeline import misaki.espeak,
which imports phonemizer and espeakng-loader. Those packages are denied by
the license policy and are not installed. This module loads
kokoro.model.KModel or an already-loaded MLX model and runs misaki.en.G2P
with fallback=skip_unknown_word, so unknown words are skipped and neither
denied package is imported.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ._engine_helpers import skip_unknown_word

_REPO = "hexgrad/Kokoro-82M"
_MLX_REPO = "mlx-community/Kokoro-82M-bf16"



def _kmodel_class() -> Any:
    """Load kokoro.model.KModel without running kokoro/__init__.py.

    That package initializer imports KPipeline, and KPipeline imports
    misaki.espeak, which imports phonemizer.
    """
    import sys
    import types
    from importlib.metadata import distribution

    existing = sys.modules.get("kokoro.model")
    if existing is not None and hasattr(existing, "KModel"):
        return existing.KModel
    root = Path(distribution("kokoro").locate_file("kokoro"))
    pkg = sys.modules.get("kokoro")
    if pkg is None or not getattr(pkg, "__path__", None):
        import importlib.machinery

        pkg = types.ModuleType("kokoro")
        pkg.__path__ = [str(root)]
        pkg.__package__ = "kokoro"
        pkg.__spec__ = importlib.machinery.ModuleSpec(
            "kokoro", loader=None, is_package=True,
        )
        pkg.__spec__.submodule_search_locations = pkg.__path__
        sys.modules["kokoro"] = pkg
    from kokoro.model import KModel

    return KModel

def _english_g2p(british: bool) -> Any:
    from misaki import en

    return en.G2P(trf=False, british=british, fallback=skip_unknown_word, unk="")


def _tokens_to_ps(tokens: list) -> str:
    return "".join(t.phonemes + (" " if t.whitespace else "") for t in tokens).strip()


def _waterfall_last(tokens: list, next_count: int) -> int:
    for w in ("!.?…", ":;", ",—"):
        z = next(
            (i for i, t in reversed(list(enumerate(tokens))) if t.phonemes in set(w)),
            None,
        )
        if z is None:
            continue
        z += 1
        if z < len(tokens) and tokens[z].phonemes in {")", "”"}:
            z += 1
        if next_count - len(_tokens_to_ps(tokens[:z])) <= 510:
            return z
    return len(tokens)


def _token_chunks(tokens: list) -> list[str]:
    out: list[str] = []
    tks: list = []
    pcount = 0
    for t in tokens:
        t.phonemes = "" if t.phonemes is None else t.phonemes
        next_ps = t.phonemes + (" " if t.whitespace else "")
        next_pcount = pcount + len(next_ps.rstrip())
        if next_pcount > 510:
            z = _waterfall_last(tks, next_pcount)
            out.append(_tokens_to_ps(tks[:z]))
            tks = tks[z:]
            pcount = len(_tokens_to_ps(tks))
        tks.append(t)
        pcount += len(next_ps)
    if tks:
        out.append(_tokens_to_ps(tks))
    return [ps[:510] for ps in out if ps]


def _phoneme_chunks(g2p: Any, text: str) -> list[str]:
    chunks: list[str] = []
    for segment in re.split(r"\n+", text.strip()):
        if not segment.strip():
            continue
        _ps, tokens = g2p(segment)
        chunks.extend(_token_chunks(tokens))
    return chunks


def _result(audio: Any, phonemes: str, pred_dur: Any) -> SimpleNamespace:
    return SimpleNamespace(audio=audio, phonemes=phonemes, pred_dur=pred_dur)


class _EnglishVoices:
    lang_code: str
    voices: dict[str, Any]
    _g2p: dict[str, Any]

    def _g2p_for(self, voice: str) -> Any:
        lang = voice[:1]
        if lang not in ("a", "b"):
            lang = self.lang_code
        return self._g2p[lang]


class TorchKokoroPipeline(_EnglishVoices):
    """PyTorch Kokoro, called like KPipeline: pipe(text, voice=, speed=)."""

    def __init__(self, lang: str, bundled_assets: Path | None = None) -> None:
        import torch
        KModel = _kmodel_class()

        self.lang_code = lang if lang in ("a", "b") else "a"
        self._bundled = bundled_assets
        device = "cuda" if torch.cuda.is_available() else "cpu"
        if bundled_assets is not None:
            model = KModel(
                repo_id=_REPO,
                config=str(bundled_assets / "config.json"),
                model=str(bundled_assets / "kokoro-v1_0.pth"),
            )
        else:
            model = KModel(repo_id=_REPO)
        self.model = model.to(device).eval()
        self.voices = {}
        self._g2p = {"a": _english_g2p(False), "b": _english_g2p(True)}

    def _voice_path(self, voice: str) -> str:
        if voice.endswith(".pt"):
            return voice
        if self._bundled is not None:
            bundled = self._bundled / "voices" / f"{voice}.pt"
            if bundled.is_file():
                return str(bundled)
        from huggingface_hub import hf_hub_download

        return hf_hub_download(repo_id=_REPO, filename=f"voices/{voice}.pt")

    def _load_voice(self, voice: str) -> Any:
        import torch

        if voice in self.voices:
            return self.voices[voice]
        packs = [
            torch.load(self._voice_path(one), weights_only=True)
            for one in voice.split(",")
        ]
        pack = packs[0] if len(packs) == 1 else torch.mean(torch.stack(packs), dim=0)
        self.voices[voice] = pack
        return pack

    def __call__(self, text: str, *, voice: str, speed: float = 1.0):
        pack = self._load_voice(voice).to(self.model.device)
        for ps in _phoneme_chunks(self._g2p_for(voice), text):
            output = self.model(ps, pack[len(ps) - 1], speed, return_output=True)
            yield _result(output.audio, ps, output.pred_dur)


class MlxBarePipeline(_EnglishVoices):
    """Apple GPU Kokoro without mlx-audio's espeak-importing pipeline."""

    def __init__(self, model: Any, lang: str) -> None:
        self.model = model
        self.lang_code = lang if lang in ("a", "b") else "a"
        self.voices = {}
        self._g2p = {"a": _english_g2p(False), "b": _english_g2p(True)}
        self._model_path = getattr(getattr(model, "config", None), "model_path", None)

    def _voice_file(self, voice: str) -> str:
        if voice.endswith(".safetensors"):
            return voice
        if self._model_path is not None:
            local = Path(self._model_path) / "voices" / f"{voice}.safetensors"
            if local.is_file():
                return str(local)
        from huggingface_hub import hf_hub_download

        return hf_hub_download(
            repo_id=_MLX_REPO, filename=f"voices/{voice}.safetensors",
        )

    def _load_voice(self, voice: str) -> Any:
        import mlx.core as mx
        from mlx_audio.tts.models.kokoro.voice import load_voice_tensor

        if voice in self.voices:
            return self.voices[voice]
        packs = [load_voice_tensor(self._voice_file(one)) for one in voice.split(",")]
        pack = packs[0] if len(packs) == 1 else mx.mean(mx.stack(packs), axis=0)
        self.voices[voice] = pack
        return pack

    def __call__(self, text: str, *, voice: str, speed: float = 1.0):
        pack = self._load_voice(voice)
        for ps in _phoneme_chunks(self._g2p_for(voice), text):
            output = self.model(ps, pack[len(ps) - 1], speed, return_output=True)
            yield _result(output.audio, ps, output.pred_dur)
