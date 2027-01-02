"""Unit tests for the Apache-2.0 RT-DETRv2 r18vd Droid object overlay."""
from __future__ import annotations

from types import SimpleNamespace
import numpy as np

from jaeger_droid.person_overlay import (
    PersonOverlay,
    RTDETR_MODEL_ID,
    RTDETR_REVISION,
    RtDetrObjectDetector,
    resolve_rtdetr_model_source,
)


class _FakeProcessor:
    def __call__(self, *, images, return_tensors):
        assert return_tensors == "pt"
        return {"pixel_values": images}

    def post_process_object_detection(self, outputs, *, threshold, target_sizes):
        assert threshold == 0.42
        assert target_sizes == [(360, 640)]
        return [{
            "scores": [0.91, 0.55, 0.72],
            "labels": [0, 8, 63],  # person, boat (outdoor < 0.68 filtered), laptop
            "boxes": [[200.0, 40.0, 420.0, 340.0], [10.0, 10.0, 50.0, 50.0], [460.0, 180.0, 610.0, 310.0]],
        }]


class _FakeModel:
    config = SimpleNamespace(id2label={0: "person", 8: "boat", 63: "laptop"})

    def __call__(self, **kwargs):
        return kwargs


def test_rtdetr_constants_and_detect_filters_indoor_false_positives(monkeypatch) -> None:
    import sys
    from contextlib import nullcontext

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(no_grad=nullcontext))
    assert RTDETR_MODEL_ID == "PekingU/rtdetr_v2_r18vd"
    assert len(RTDETR_REVISION) == 40
    det = RtDetrObjectDetector(
        conf_threshold=0.42,
        processor=_FakeProcessor(),
        model=_FakeModel(),
    )
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    objs = det.detect(frame)
    assert [o["label"] for o in objs] == ["person", "laptop"]
    assert objs[0]["position"] == "center"
    assert objs[0]["bbox"] == [200, 40, 220, 300]
    assert objs[1]["position"] == "right"


def test_resolve_rtdetr_model_source_uses_env_override(tmp_path, monkeypatch) -> None:
    model_dir = tmp_path / "rtdetr_v2_r18vd"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("JAEGER_RTDETR_MODEL_DIR", str(model_dir))
    assert resolve_rtdetr_model_source(tmp_path) == model_dir


def test_person_overlay_initializes_without_cached_weights(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("JAEGER_RTDETR_MODEL_DIR", raising=False)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    overlay = PersonOverlay()
    snap = overlay.snapshot()
    assert snap["object_detector_ready"] is False
    assert snap["objects"] == []
