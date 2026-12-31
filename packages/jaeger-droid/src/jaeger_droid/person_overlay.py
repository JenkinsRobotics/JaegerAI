"""Real-time local face + 80-class object overlay for the Droid camera preview.

Draws named faces (YuNet + SFace via PeopleRegistry) and live objects
(RT-DETRv2 r18vd, PekingU/rtdetr_v2_r18vd, Apache-2.0) on the preview MJPEG
stream while leaving raw frames sent to the active vision model unannotated.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

RTDETR_MODEL_ID = "PekingU/rtdetr_v2_r18vd"
RTDETR_REVISION = "5650961749fa93567c0d46fc7f43ea4f9e914107"

# Standard 80 COCO object labels (RT-DETRv2 COCO class order)
COCO_CLASSES: tuple[str, ...] = (
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck",
    "boat", "traffic light", "fire hydrant", "stop sign", "parking meter", "bench",
    "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra",
    "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove",
    "skateboard", "surfboard", "tennis racket", "bottle", "wine glass", "cup",
    "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse",
    "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear",
    "hair drier", "toothbrush",
)


_OUTDOOR_ONLY_CLASSES: frozenset[str] = frozenset({
    "airplane", "bus", "train", "truck", "boat", "traffic light", "fire hydrant",
    "stop sign", "parking meter", "horse", "sheep", "cow", "elephant", "bear",
    "zebra", "giraffe", "kite", "surfboard",
})


def resolve_rtdetr_model_source(models_dir: Path | None = None) -> Path | None:
    """Return a local cached directory for PekingU/rtdetr_v2_r18vd without network I/O."""
    env_dir = os.environ.get("JAEGER_RTDETR_MODEL_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir).expanduser()
        if cand.is_dir() and (cand / "config.json").is_file():
            return cand
    base = models_dir or (Path.home() / ".cache/jaeger/models")
    local_dir = base / "rtdetr_v2_r18vd"
    if local_dir.is_dir() and (local_dir / "config.json").is_file():
        return local_dir
    hub_root = Path(
        os.environ.get("HF_HUB_CACHE")
        or (Path(os.environ.get("HF_HOME", str(Path.home() / ".cache/huggingface"))) / "hub")
    ).expanduser()
    snaps = hub_root / f"models--{RTDETR_MODEL_ID.replace('/', '--')}" / "snapshots"
    if snaps.is_dir():
        candidates = sorted(
            (d for d in snaps.iterdir() if d.is_dir() and (d / "config.json").is_file()),
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            return candidates[0]
    return None


class RtDetrObjectDetector:
    """Apache-2.0 CPU RT-DETRv2 r18vd object detector (indoor false-positive filtered)."""

    def __init__(
        self,
        model_source: Path | str = RTDETR_MODEL_ID,
        *,
        conf_threshold: float = 0.42,
        revision: str = RTDETR_REVISION,
        local_files_only: bool = True,
        processor: Any = None,
        model: Any = None,
    ) -> None:
        self._conf = float(conf_threshold)
        self._source = str(model_source)
        if processor is not None and model is not None:
            self._processor = processor
            self._model = model
            return
        from transformers import AutoImageProcessor, AutoModelForObjectDetection

        load_kwargs: dict[str, Any] = {"local_files_only": local_files_only}
        if not Path(self._source).is_dir():
            load_kwargs["revision"] = revision
        self._processor = AutoImageProcessor.from_pretrained(self._source, **load_kwargs)
        self._model = AutoModelForObjectDetection.from_pretrained(self._source, **load_kwargs)
        self._model.eval()

    def detect(self, image: Any) -> list[dict[str, Any]]:
        import torch
        from PIL import Image

        orig_h, orig_w = int(image.shape[0]), int(image.shape[1])
        if orig_h <= 0 or orig_w <= 0:
            return []

        rgb = image[:, :, ::-1]
        pil_img = Image.fromarray(rgb)
        inputs = self._processor(images=pil_img, return_tensors="pt")
        with torch.no_grad():
            outputs = self._model(**inputs)

        processed = self._processor.post_process_object_detection(
            outputs,
            threshold=self._conf,
            target_sizes=[(orig_h, orig_w)],
        )[0]

        id2label = getattr(getattr(self._model, "config", None), "id2label", None) or {}
        results: list[dict[str, Any]] = []
        for score_t, label_t, box_t in zip(processed["scores"], processed["labels"], processed["boxes"]):
            conf = float(score_t.item() if hasattr(score_t, "item") else score_t)
            cid = int(label_t.item() if hasattr(label_t, "item") else label_t)
            label = str(id2label.get(cid, id2label.get(str(cid), COCO_CLASSES[cid] if 0 <= cid < len(COCO_CLASSES) else str(cid))))
            if label in _OUTDOOR_ONLY_CLASSES and conf < 0.68:
                continue
            x1, y1, x2, y2 = [float(v.item() if hasattr(v, "item") else v) for v in box_t]
            x = max(0, int(round(x1)))
            y = max(0, int(round(y1)))
            w = max(0, int(round(x2 - x1)))
            h = max(0, int(round(y2 - y1)))
            if w <= 0 or h <= 0:
                continue
            cx_norm = (x + w * 0.5) / float(max(1, orig_w))
            pos = "left" if cx_norm < 0.36 else ("right" if cx_norm > 0.64 else "center")
            results.append({
                "label": label,
                "confidence": round(conf, 3),
                "bbox": [x, y, w, h],
                "position": pos,
            })
        results.sort(key=lambda item: -item["confidence"])
        return results


class PersonOverlay:
    """Renders real-time named face boxes + RT-DETRv2 object boxes + semantic vision HUD onto preview frames."""

    def __init__(self, people_registry: Any = None, *, on_detections: Any = None, semantic_getter: Any = None):
        try:
            import cv2
        except ImportError:
            cv2 = None

        self._cv2_available = cv2 is not None
        self.people_registry = people_registry
        self._on_detections = on_detections
        self._semantic_getter = semantic_getter
        self._lock = threading.RLock()
        models_dir = Path.home() / ".cache/jaeger/models"
        yunet_path = models_dir / "yunet.onnx"
        self.detector = (
            cv2.FaceDetectorYN.create(str(yunet_path), "", (640, 360), 0.72)
            if cv2 is not None and yunet_path.is_file()
            else None
        )
        rtdetr_dir = resolve_rtdetr_model_source(models_dir)
        self._object_detector: RtDetrObjectDetector | None = None
        self._detector_model_name = rtdetr_dir.name if rtdetr_dir is not None else ""
        if cv2 is not None and rtdetr_dir is not None:
            try:
                self._object_detector = RtDetrObjectDetector(rtdetr_dir, conf_threshold=0.42, local_files_only=True)
            except Exception as exc:  # noqa: BLE001
                logger.debug("__init__: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                self._object_detector = None

        self.boxes: list[tuple[int, int, int, int]] = []
        self.labels: list[tuple[str, bool]] = []
        self.faces_meta: list[dict[str, Any]] = []
        self.objects: list[dict[str, Any]] = []
        self.frame_size = (640, 360)
        self.next_detection = 0.0
        self.next_object_detection = 0.0
        self.last_updated_at = 0.0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ts": round(self.last_updated_at, 3),
                "frame_size": list(self.frame_size),
                "object_detector_ready": self._object_detector is not None,
                "faces": list(self.faces_meta),
                "objects": list(self.objects),
            }

    def primary_face_offset(self) -> tuple[float, float] | None:
        """Return normalized (dx, dy) in [-0.5, 0.5] of the largest visible face relative to frame center."""
        with self._lock:
            if not len(self.boxes):
                return None
            fw, fh = self.frame_size
            if fw <= 0 or fh <= 0:
                return None
            best = max(self.boxes, key=lambda b: int(b[2]) * int(b[3]))
            cx = (float(best[0]) + float(best[2]) * 0.5) / float(fw)
            cy = (float(best[1]) + float(best[3]) * 0.5) / float(fh)
            return (cx - 0.5, cy - 0.5)

    def render(self, jpeg: bytes) -> bytes:
        if not self._cv2_available:
            return jpeg
        import cv2
        import numpy as np

        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return jpeg
        fh, fw = int(image.shape[0]), int(image.shape[1])
        now_mono = time.monotonic()
        changed = False

        with self._lock:
            self.frame_size = (fw, fh)
            if now_mono >= self.next_detection:
                self.next_detection = now_mono + 0.30
                changed = True
                if self.people_registry is not None:
                    try:
                        scan = self.people_registry.detect_and_identify(jpeg, update_last_seen=False)
                        self.boxes = [f.bbox for f in scan.faces]
                        self.labels = [
                            (f"{f.name} ({f.confidence:.2f})" if (f.matched and f.name) else f"New #{f.slot}", bool(f.matched))
                            for f in scan.faces
                        ]
                        self.faces_meta = [f.to_dict() for f in scan.faces]
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("render: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                        self.boxes = []
                        self.labels = []
                        self.faces_meta = []
                elif self.detector is not None:
                    self.detector.setInputSize((fw, fh))
                    _, faces = self.detector.detect(image)
                    if faces is None:
                        self.boxes = []
                        self.labels = []
                        self.faces_meta = []
                    else:
                        self.boxes = [tuple(int(v) for v in row[:4]) for row in faces]
                        self.labels = [(f"Person #{i + 1}", False) for i in range(len(self.boxes))]
                        self.faces_meta = [
                            {"slot": i + 1, "bbox": list(b), "matched": False, "name": None}
                            for i, b in enumerate(self.boxes)
                        ]

            if self._object_detector is not None and now_mono >= self.next_object_detection:
                self.next_object_detection = now_mono + 0.65
                changed = True
                try:
                    self.objects = self._object_detector.detect(image)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("render: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    self.objects = []

            if changed:
                self.last_updated_at = time.time()
                if callable(self._on_detections):
                    try:
                        self._on_detections(self.snapshot())
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)

            draw_objects = list(self.objects)
            draw_boxes = list(self.boxes)
            draw_labels = list(self.labels)

        # Draw object boxes first (amber/teal), skipping generic 'person' box when named faces are already boxed
        has_faces = len(draw_boxes) > 0
        for obj in draw_objects:
            lbl = str(obj.get("label") or "")
            if lbl == "person" and has_faces:
                continue
            x, y, w, h = obj["bbox"]
            conf = float(obj.get("confidence") or 0.0)
            color = (245, 190, 66) if lbl != "person" else (180, 180, 180)  # BGR teal-gold
            cv2.rectangle(image, (x, y), (x + w, y + h), color, 2)
            tag = f"{lbl} {int(conf * 100)}%"
            (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
            ty = max(th + 6, y - 4)
            cv2.rectangle(image, (x, ty - th - 5), (x + tw + 8, ty + 2), (20, 24, 32), -1)
            cv2.putText(image, tag, (x + 4, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.48, color, 1, cv2.LINE_AA)

        # Draw face identity boxes on top (green for known people, cyan for unrecognized)
        for idx, (x, y, width, height) in enumerate(draw_boxes):
            label, known = draw_labels[idx] if idx < len(draw_labels) else ("Person", False)
            color = (128, 235, 70) if known else (255, 210, 80)
            cv2.rectangle(image, (x, y), (x + width, y + height), color, 2)
            (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.54, 2)
            ty = max(th + 6, y - 5)
            cv2.rectangle(image, (x, ty - th - 5), (x + tw + 10, ty + 3), (15, 22, 18), -1)
            cv2.putText(image, label, (x + 5, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.54, color, 2, cv2.LINE_AA)

        # Draw compact semantic-vision HUD strip at bottom if the vision model recently identified objects
        semantic_items: list[dict[str, Any]] = []
        if callable(self._semantic_getter):
            try:
                sem = self._semantic_getter() or {}
                if time.time() - float(sem.get("semantic_ts") or 0.0) < 45.0:
                    semantic_items = list(sem.get("semantic_objects") or [])[:6]
            except Exception as exc:  # noqa: BLE001
                logger.debug("render: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                semantic_items = []

        if semantic_items:
            tags = " · ".join(str(x.get("label") or "") for x in semantic_items if x.get("label"))
            if tags:
                hud = f"VISION: {tags[:88]}"
                (tw, th), _ = cv2.getTextSize(hud, cv2.FONT_HERSHEY_SIMPLEX, 0.46, 1)
                cv2.rectangle(image, (8, max(8, fh - th - 16)), (min(fw - 8, tw + 22), fh - 6), (18, 16, 30), -1)
                cv2.putText(image, hud, (14, fh - 11), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (230, 175, 255), 1, cv2.LINE_AA)

        if not draw_boxes and not draw_objects and not semantic_items:
            return jpeg
        ok, encoded = cv2.imencode(".jpg", image)
        return encoded.tobytes() if ok else jpeg
