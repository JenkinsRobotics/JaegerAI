"""Local multi-person face + voice identification and persistent memory registry.

Strict standalone package module (no jaeger_ai / jaeger_agent / jaeger_os imports).
Uses OpenCV YuNet (yunet.onnx) + SFace (sface.onnx) for real-time multi-face
detection & 128-D identity matching, and WeSpeaker (wespeaker.onnx) for speaker
identity matching. All profiles live locally under ``<state_dir>/people/``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import logging
logger = logging.getLogger(__name__)

_DEFAULT_FACE_COSINE_THRESHOLD = 0.38
_DEFAULT_VOICE_COSINE_THRESHOLD = 0.62
_MAX_FACE_EMBEDDINGS = 8
_MAX_VOICE_EMBEDDINGS = 6


def _default_state_dir() -> Path:
    env = (os.environ.get("JAEGER_STATE_DIR") or "").strip()
    return Path(env).expanduser() if env else (Path.home() / ".jaeger")


def _default_models_dir() -> Path:
    env = (os.environ.get("JAEGER_MODELS_CACHE_DIR") or "").strip()
    return Path(env).expanduser() if env else (Path.home() / ".cache/jaeger/models")


def _slugify(name: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return clean[:32] or f"person_{uuid.uuid4().hex[:6]}"


@dataclass(slots=True)
class DetectedFace:
    slot: int
    bbox: tuple[int, int, int, int]  # x, y, w, h
    cx: float  # normalized 0..1
    cy: float  # normalized 0..1
    dx: float  # offset from center (-0.5..0.5)
    dy: float  # offset from center (-0.5..0.5)
    area_ratio: float
    det_score: float
    matched: bool = False
    person_id: str | None = None
    name: str | None = None
    role: str | None = None
    confidence: float = 0.0
    position_label: str = "center"
    _embedding: Any = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "bbox": list(self.bbox),
            "cx": round(self.cx, 4),
            "cy": round(self.cy, 4),
            "dx": round(self.dx, 4),
            "dy": round(self.dy, 4),
            "area_ratio": round(self.area_ratio, 5),
            "det_score": round(self.det_score, 3),
            "matched": self.matched,
            "person_id": self.person_id,
            "name": self.name,
            "role": self.role,
            "confidence": round(self.confidence, 3),
            "position": self.position_label,
        }


@dataclass(slots=True)
class RoomPeopleScan:
    ts: float
    frame_size: tuple[int, int]
    faces: list[DetectedFace] = field(default_factory=list)
    detector_available: bool = True
    recognizer_available: bool = True
    error: str = ""

    @property
    def total_faces(self) -> int:
        return len(self.faces)

    @property
    def known_faces(self) -> list[DetectedFace]:
        return [f for f in self.faces if f.matched and f.name]

    @property
    def unknown_faces(self) -> list[DetectedFace]:
        return [f for f in self.faces if not f.matched]

    @property
    def primary_offset(self) -> tuple[float, float] | None:
        if not self.faces:
            return None
        best = max(self.faces, key=lambda f: f.area_ratio)
        return (best.dx, best.dy)

    def summary_text(self) -> str:
        if self.error:
            return f"Camera face scan unavailable: {self.error}"
        if not self.faces:
            return "No faces currently visible in frame."
        parts: list[str] = []
        for f in self.faces:
            if f.matched and f.name:
                role_s = f" ({f.role})" if f.role else ""
                parts.append(f"{f.name}{role_s} on the {f.position_label} [conf={f.confidence:.2f}]")
            else:
                parts.append(f"unrecognized person #{f.slot} on the {f.position_label}")
        return f"{len(self.faces)} person(s) visible: " + "; ".join(parts) + "."

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": round(self.ts, 3),
            "frame_size": list(self.frame_size),
            "total_faces": self.total_faces,
            "known_count": len(self.known_faces),
            "unknown_count": len(self.unknown_faces),
            "known_names": [f.name for f in self.known_faces if f.name],
            "primary_offset": list(self.primary_offset) if self.primary_offset else None,
            "faces": [f.to_dict() for f in self.faces],
            "summary": self.summary_text(),
            "detector_available": self.detector_available,
            "recognizer_available": self.recognizer_available,
            "error": self.error,
        }


class PeopleRegistry:
    """Local multi-person face + voice registry stored under ``<state_dir>/people/``."""

    def __init__(
        self,
        state_dir: Path | str | None = None,
        models_dir: Path | str | None = None,
        *,
        face_threshold: float = _DEFAULT_FACE_COSINE_THRESHOLD,
        voice_threshold: float = _DEFAULT_VOICE_COSINE_THRESHOLD,
    ) -> None:
        self._state_dir = Path(state_dir).expanduser() if state_dir else _default_state_dir()
        self._dir = self._state_dir / "people"
        self._emb_dir = self._dir / "embeddings"
        self._registry_path = self._dir / "registry.json"
        self._models_dir = Path(models_dir).expanduser() if models_dir else _default_models_dir()
        self._face_threshold = float(face_threshold)
        self._voice_threshold = float(voice_threshold)
        self._lock = threading.RLock()
        self._detector: Any = None
        self._recognizer: Any = None
        self._voice_ort: Any = None
        self._last_scan: RoomPeopleScan | None = None
        self._dir.mkdir(parents=True, exist_ok=True)
        self._emb_dir.mkdir(parents=True, exist_ok=True)
        if not self._registry_path.is_file():
            self._save_registry_locked({"version": 1, "people": {}})

    @property
    def last_scan(self) -> RoomPeopleScan | None:
        with self._lock:
            return self._last_scan

    def _load_registry_locked(self) -> dict[str, Any]:
        try:
            raw = json.loads(self._registry_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("people"), dict):
                return raw
        except (OSError, ValueError) as exc:
            logger.debug("_load_registry_locked: suppressed %s: %s", type(exc).__name__, exc)
        return {"version": 1, "people": {}}

    def _save_registry_locked(self, data: dict[str, Any]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._registry_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._registry_path)

    def _load_face_models_locked(self) -> tuple[Any, Any]:
        import cv2

        if self._detector is None:
            yunet = self._models_dir / "yunet.onnx"
            if yunet.is_file():
                self._detector = cv2.FaceDetectorYN.create(str(yunet), "", (640, 360), 0.78)
        if self._recognizer is None:
            sface = self._models_dir / "sface.onnx"
            if sface.is_file():
                self._recognizer = cv2.FaceRecognizerSF.create(str(sface), "")
        return self._detector, self._recognizer

    def _load_voice_model_locked(self) -> Any:
        if self._voice_ort is None:
            wespeaker = self._models_dir / "wespeaker.onnx"
            if wespeaker.is_file():
                import onnxruntime as ort

                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 2
                self._voice_ort = ort.InferenceSession(
                    str(wespeaker), sess_options=opts, providers=["CPUExecutionProvider"]
                )
        return self._voice_ort

    def _emb_path(self, person_id: str, kind: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_.-]+", "_", person_id)
        return self._emb_dir / f"{safe}_{kind}.npy"

    def _load_embeddings_locked(self, person_id: str, kind: str) -> Any:
        import numpy as np

        path = self._emb_path(person_id, kind)
        if not path.is_file():
            return None
        try:
            arr = np.load(path, allow_pickle=False)
            if arr.ndim == 1:
                arr = arr[None, :]
            return arr.astype(np.float32)
        except Exception as exc:  # noqa: BLE001
            logger.debug("_load_embeddings_locked: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
            return None

    def _append_embedding_locked(self, person_id: str, kind: str, vec: Any, max_items: int) -> int:
        import numpy as np

        v = np.asarray(vec, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(v))
        if norm <= 1e-8:
            return 0
        v = v / norm
        existing = self._load_embeddings_locked(person_id, kind)
        if existing is None or existing.size == 0:
            merged = v[None, :]
        else:
            # Avoid near-duplicate embeddings (>0.96 cosine) so diversity is preserved
            sims = existing @ v
            if float(np.max(sims)) > 0.96 and len(existing) >= 2:
                idx = int(np.argmax(sims))
                blended = existing[idx] * 0.7 + v * 0.3
                existing[idx] = blended / max(float(np.linalg.norm(blended)), 1e-8)
                merged = existing
            else:
                merged = np.vstack([existing, v[None, :]])[-max_items:]
        path = self._emb_path(person_id, kind)
        self._emb_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self._emb_dir, suffix=".npy", delete=False) as tmp:
            tmp_name = tmp.name
            np.save(tmp, merged, allow_pickle=False)
        os.replace(tmp_name, path)
        return int(len(merged))

    def _match_embedding_locked(
        self, vec: Any, kind: str, threshold: float
    ) -> tuple[str | None, dict[str, Any] | None, float]:
        import numpy as np

        if vec is None:
            return None, None, 0.0
        v = np.asarray(vec, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(v))
        if norm <= 1e-8:
            return None, None, 0.0
        v = v / norm
        reg = self._load_registry_locked()
        best_pid: str | None = None
        best_meta: dict[str, Any] | None = None
        best_score = -1.0
        for pid, meta in reg.get("people", {}).items():
            embs = self._load_embeddings_locked(pid, kind)
            if embs is None or embs.size == 0:
                continue
            score = float(np.max(embs @ v))
            if score > best_score:
                best_score = score
                best_pid = pid
                best_meta = meta
        if best_pid is not None and best_score >= threshold:
            return best_pid, best_meta, best_score
        return None, None, max(0.0, best_score)

    @staticmethod
    def _position_label(cx: float) -> str:
        if cx < 0.36:
            return "left"
        if cx > 0.64:
            return "right"
        return "center"

    def detect_and_identify(self, jpeg_bytes: bytes, *, update_last_seen: bool = True) -> RoomPeopleScan:
        """Detect all faces in a JPEG frame and identify each against local embeddings."""
        now = time.time()
        try:
            import cv2
            import numpy as np
        except Exception as exc:  # noqa: BLE001
            logger.debug("detect_and_identify: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            scan = RoomPeopleScan(ts=now, frame_size=(0, 0), detector_available=False, recognizer_available=False, error=str(exc))
            with self._lock:
                self._last_scan = scan
            return scan

        arr = np.frombuffer(jpeg_bytes or b"", dtype=np.uint8)
        image = cv2.imdecode(arr, cv2.IMREAD_COLOR) if arr.size else None
        if image is None:
            scan = RoomPeopleScan(ts=now, frame_size=(0, 0), error="invalid_jpeg")
            with self._lock:
                self._last_scan = scan
            return scan

        fh, fw = int(image.shape[0]), int(image.shape[1])
        with self._lock:
            detector, recognizer = self._load_face_models_locked()
            if detector is None:
                scan = RoomPeopleScan(
                    ts=now,
                    frame_size=(fw, fh),
                    detector_available=False,
                    recognizer_available=recognizer is not None,
                    error="yunet.onnx_missing",
                )
                self._last_scan = scan
                return scan

            detector.setInputSize((fw, fh))
            _, raw_faces = detector.detect(image)
            detected: list[DetectedFace] = []
            if raw_faces is not None and len(raw_faces) > 0:
                # Sort left-to-right so slot 1, 2, 3 match natural room order
                rows = sorted(raw_faces, key=lambda r: float(r[0]) + float(r[2]) * 0.5)
                frame_area = float(max(1, fw * fh))
                reg = self._load_registry_locked()
                reg_dirty = False
                used_pids: set[str] = set()
                for idx, row in enumerate(rows, start=1):
                    x, y, w, h = int(row[0]), int(row[1]), int(row[2]), int(row[3])
                    area_ratio = (max(0, w) * max(0, h)) / frame_area
                    score = float(row[14]) if len(row) > 14 else 1.0
                    # Allow real people sitting across the room on 640x360 streams (~30px face) while filtering tiny noise
                    if w < 22 or h < 22 or area_ratio < 0.002 or score < 0.72:
                        continue
                    cx = (float(x) + float(w) * 0.5) / float(max(1, fw))
                    cy = (float(y) + float(h) * 0.5) / float(max(1, fh))
                    emb = None
                    matched = False
                    pid = None
                    name = None
                    role = None
                    conf = 0.0
                    if recognizer is not None:
                        try:
                            aligned = recognizer.alignCrop(image, row)
                            feat = recognizer.feature(aligned)
                            v = np.asarray(feat, dtype=np.float32).ravel()
                            norm = float(np.linalg.norm(v))
                            if norm > 1e-8:
                                emb = v / norm
                                m_pid, m_meta, m_score = self._match_embedding_locked(
                                    emb, "face", self._face_threshold
                                )
                                if m_pid and m_meta and m_pid not in used_pids:
                                    used_pids.add(m_pid)
                                    matched = True
                                    pid = m_pid
                                    name = str(m_meta.get("name") or m_pid)
                                    role = str(m_meta.get("role") or "friend")
                                    conf = m_score
                                    if update_last_seen:
                                        m_meta["last_seen_at"] = now
                                        m_meta["seen_count"] = int(m_meta.get("seen_count") or 0) + 1
                                        reg_dirty = True
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("detect_and_identify: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                            emb = None
                    detected.append(
                        DetectedFace(
                            slot=idx,
                            bbox=(x, y, w, h),
                            cx=cx,
                            cy=cy,
                            dx=cx - 0.5,
                            dy=cy - 0.5,
                            area_ratio=area_ratio,
                            det_score=score,
                            matched=matched,
                            person_id=pid,
                            name=name,
                            role=role,
                            confidence=conf,
                            position_label=self._position_label(cx),
                            _embedding=emb,
                        )
                    )
                if reg_dirty:
                    self._save_registry_locked(reg)

            scan = RoomPeopleScan(
                ts=now,
                frame_size=(fw, fh),
                faces=detected,
                detector_available=True,
                recognizer_available=recognizer is not None,
            )
            self._last_scan = scan
            return scan

    def _find_or_create_person_locked(
        self,
        reg: dict[str, Any],
        *,
        name: str,
        role: str = "friend",
        notes: str = "",
        person_id: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("person name is required")
        people = reg.setdefault("people", {})
        # Match existing by explicit person_id or case-insensitive name
        target_pid = person_id if (person_id and person_id in people) else None
        if target_pid is None:
            low = clean_name.lower()
            for pid, meta in people.items():
                if str(meta.get("name") or "").strip().lower() == low:
                    target_pid = pid
                    break
        now = time.time()
        if target_pid is None:
            base = _slugify(clean_name)
            target_pid = base if base not in people else f"{base}_{uuid.uuid4().hex[:4]}"
            people[target_pid] = {
                "person_id": target_pid,
                "name": clean_name,
                "role": (role or "friend").strip() or "friend",
                "notes": (notes or "").strip(),
                "face_samples": 0,
                "voice_samples": 0,
                "first_seen_at": now,
                "last_seen_at": now,
                "seen_count": 1,
            }
        else:
            meta = people[target_pid]
            meta["name"] = clean_name
            if role:
                meta["role"] = role.strip()
            if notes:
                old_notes = str(meta.get("notes") or "").strip()
                new_n = notes.strip()
                if new_n and new_n not in old_notes:
                    meta["notes"] = f"{old_notes}; {new_n}".strip("; ") if old_notes else new_n
            meta["last_seen_at"] = now
        return target_pid, people[target_pid]

    def enroll_face_from_frame(
        self,
        jpeg_bytes: bytes,
        *,
        name: str,
        role: str = "friend",
        notes: str = "",
        position: str = "auto",
        face_slot: int | None = None,
        person_id: str | None = None,
    ) -> dict[str, Any]:
        """Enroll a visible person's face from a live JPEG frame.

        When multiple people are in the room and ``position == "auto"``, prefers
        the largest *unrecognized* face (so introducing a friend sitting next to
        an already-known owner enrolls the friend automatically).
        """
        scan = self.detect_and_identify(jpeg_bytes, update_last_seen=False)
        if scan.error:
            return {"ok": False, "error": scan.error, "scan": scan.to_dict()}
        if not scan.faces:
            return {"ok": False, "error": "no_face_in_frame", "scan": scan.to_dict()}
        if not scan.recognizer_available:
            return {"ok": False, "error": "sface.onnx_missing", "scan": scan.to_dict()}

        chosen: DetectedFace | None = None
        if face_slot is not None:
            for f in scan.faces:
                if f.slot == int(face_slot):
                    chosen = f
                    break
        if chosen is None:
            pos = (position or "auto").strip().lower()
            if pos in ("left", "center", "right"):
                matching_pos = [f for f in scan.faces if f.position_label == pos]
                if matching_pos:
                    chosen = max(matching_pos, key=lambda f: f.area_ratio)
            if chosen is None:
                # If name already matches someone currently visible, add another angle to them
                low = (name or "").strip().lower()
                same_name = [f for f in scan.faces if f.matched and (f.name or "").lower() == low]
                if same_name:
                    chosen = max(same_name, key=lambda f: f.area_ratio)
                else:
                    # Otherwise prefer largest unrecognized face, else largest overall
                    unknowns = [f for f in scan.faces if not f.matched]
                    pool = unknowns if unknowns else scan.faces
                    chosen = max(pool, key=lambda f: f.area_ratio)

        if chosen is None or chosen._embedding is None:
            return {"ok": False, "error": "face_embedding_failed", "scan": scan.to_dict()}

        with self._lock:
            reg = self._load_registry_locked()
            pid, meta = self._find_or_create_person_locked(
                reg, name=name, role=role, notes=notes, person_id=person_id
            )
            count = self._append_embedding_locked(pid, "face", chosen._embedding, _MAX_FACE_EMBEDDINGS)
            meta["face_samples"] = count
            self._save_registry_locked(reg)
            # Re-run match in memory so last_scan reflects the new identity immediately
            chosen.matched = True
            chosen.person_id = pid
            chosen.name = meta["name"]
            chosen.role = meta["role"]
            chosen.confidence = 1.0
            return {
                "ok": True,
                "person": dict(meta),
                "enrolled_slot": chosen.slot,
                "enrolled_position": chosen.position_label,
                "total_faces_in_room": scan.total_faces,
                "scan": scan.to_dict(),
            }

    def _compute_voice_embedding_locked(self, pcm16_16k: bytes) -> Any:
        import kaldi_native_fbank as kaldi
        import numpy as np

        enc = self._load_voice_model_locked()
        if enc is None:
            return None
        samples = np.frombuffer(pcm16_16k or b"", dtype="<i2").astype(np.float32)
        if len(samples) < 12800 or float(np.std(samples)) < 60.0:
            return None
        opts = kaldi.FbankOptions()
        opts.frame_opts.dither = 0
        opts.frame_opts.window_type = "hamming"
        opts.mel_opts.num_bins = 80
        extractor = kaldi.OnlineFbank(opts)
        extractor.accept_waveform(16000, samples.tolist())
        if extractor.num_frames_ready < 40:
            return None
        feats = np.stack([extractor.get_frame(i) for i in range(extractor.num_frames_ready)])
        feats = feats - feats.mean(axis=0)
        vec = enc.run(None, {"input_features": feats[None, :, :]})[0].ravel().astype(np.float32)
        norm = float(np.linalg.norm(vec))
        return (vec / norm) if norm > 1e-8 else None

    def enroll_voice_from_pcm(
        self,
        pcm16_16k: bytes,
        *,
        name: str,
        role: str = "friend",
        notes: str = "",
        person_id: str | None = None,
    ) -> dict[str, Any]:
        """Enroll a person's voice embedding from 16 kHz mono int16 PCM."""
        with self._lock:
            try:
                vec = self._compute_voice_embedding_locked(pcm16_16k)
            except Exception as exc:  # noqa: BLE001
                logger.debug("enroll_voice_from_pcm: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return {"ok": False, "error": f"voice_embedding_error:{exc}"}
            if vec is None:
                return {"ok": False, "error": "need_longer_clearer_voice_sample"}
            reg = self._load_registry_locked()
            pid, meta = self._find_or_create_person_locked(
                reg, name=name, role=role, notes=notes, person_id=person_id
            )
            count = self._append_embedding_locked(pid, "voice", vec, _MAX_VOICE_EMBEDDINGS)
            meta["voice_samples"] = count
            self._save_registry_locked(reg)
            # Keep owner compatibility with legacy droid-speaker.npy
            if str(meta.get("role") or "").lower() == "owner":
                import numpy as np

                legacy = self._state_dir / "droid-speaker.npy"
                with tempfile.NamedTemporaryFile(dir=self._state_dir, suffix=".npy", delete=False) as tmp:
                    tmp_name = tmp.name
                    np.save(tmp, vec, allow_pickle=False)
                os.replace(tmp_name, legacy)
            return {"ok": True, "person": dict(meta)}

    def identify_voice_from_pcm(self, pcm16_16k: bytes) -> dict[str, Any] | None:
        """Identify the speaker from 16 kHz mono int16 PCM against all enrolled voices."""
        with self._lock:
            try:
                vec = self._compute_voice_embedding_locked(pcm16_16k)
            except Exception as exc:  # noqa: BLE001
                logger.debug("identify_voice_from_pcm: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
                return None
            if vec is None:
                return None
            pid, meta, score = self._match_embedding_locked(vec, "voice", self._voice_threshold)
            if pid and meta:
                return {
                    "matched": True,
                    "person_id": pid,
                    "name": str(meta.get("name") or pid),
                    "role": str(meta.get("role") or "friend"),
                    "confidence": round(score, 3),
                }
            return None

    def register_person_profile(
        self,
        *,
        name: str,
        role: str = "friend",
        notes: str = "",
        person_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a person record even if no camera frame is attached yet."""
        with self._lock:
            reg = self._load_registry_locked()
            _, meta = self._find_or_create_person_locked(
                reg, name=name, role=role, notes=notes, person_id=person_id
            )
            self._save_registry_locked(reg)
            return {"ok": True, "person": dict(meta)}

    def list_people(self) -> list[dict[str, Any]]:
        with self._lock:
            reg = self._load_registry_locked()
            items = [dict(v) for v in reg.get("people", {}).values()]
            items.sort(key=lambda x: (0 if x.get("role") == "owner" else 1, -float(x.get("last_seen_at") or 0.0)))
            return items

    def forget_person(self, person_id_or_name: str) -> bool:
        key = (person_id_or_name or "").strip().lower()
        if not key:
            return False
        with self._lock:
            reg = self._load_registry_locked()
            people = reg.get("people", {})
            target = None
            for pid, meta in people.items():
                if pid.lower() == key or str(meta.get("name") or "").strip().lower() == key:
                    target = pid
                    break
            if not target:
                return False
            people.pop(target, None)
            for kind in ("face", "voice"):
                p = self._emb_path(target, kind)
                if p.is_file():
                    p.unlink(missing_ok=True)
            self._save_registry_locked(reg)
            return True


__all__ = ["DetectedFace", "PeopleRegistry", "RoomPeopleScan"]
