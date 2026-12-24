"""Tests for the permanent master requirements registry and objective readiness scorer."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "docs" / "requirements" / "master_registry.json"
SCORER_PATH = ROOT / "scripts" / "score_readiness.py"


def _load_scorer():
    spec = importlib.util.spec_from_file_location("score_readiness", SCORER_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_master_registry_validates_and_covers_all_12_initiatives_and_5_categories() -> None:
    scorer = _load_scorer()
    data = scorer.load_and_validate_registry(REGISTRY_PATH)
    scores = scorer.compute_scores(data)

    for cat in ("A", "B", "C", "D", "E", "M"):
        assert cat in scores["categories"]
        assert scores["categories"][cat]["weight_sum"] == 100.0

    for track in ("software_hermes", "physical_droid", "public_distribution"):
        assert track in scores["qualification_tracks"]

    present_initiatives = {r["initiative"] for r in data["requirements"]}
    assert set(data["initiatives"]) == present_initiatives


def test_scorer_rejects_inflated_ops_credit_without_runtime_verification(tmp_path: Path) -> None:
    scorer = _load_scorer()
    data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    bad = copy.deepcopy(data)
    bad["requirements"][0]["maturity_ops"] = "live_verified"
    bad["requirements"][0]["runtime_verification"] = ""
    p = tmp_path / "bad_registry.json"
    p.write_text(json.dumps(bad), encoding="utf-8")

    with pytest.raises(ValueError, match="requires non-empty runtime_verification"):
        scorer.load_and_validate_registry(p)
