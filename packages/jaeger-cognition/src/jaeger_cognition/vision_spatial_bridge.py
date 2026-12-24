"""REP-103 3D vision-to-spatial projection bridge for camera, PTZ, and person detections.

Pure Python stdlib + ``jaeger_cognition.spatial`` + ``jaeger_contracts``.
Projects normalized 2D image bounding boxes combined with camera/PTZ pan-tilt angles
and explicit or apparent-height estimated range into REP-103 3D coordinates
(x forward, y left, z up in meters), writing confidence-weighted, TTL-decaying
``SpatialObject`` records into ``SpatialWorldStore``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from jaeger_contracts import SpatialObject

from .spatial import SpatialWorldStore

# Nominal physical heights (meters) used for pinhole range estimation when range_m is omitted
DEFAULT_NOMINAL_HEIGHTS_M: Mapping[str, float] = {
    "person": 1.70,
    "face": 0.22,
    "head": 0.24,
    "chair": 0.90,
    "bottle": 0.24,
    "cup": 0.12,
    "mug": 0.11,
    "laptop": 0.25,
    "monitor": 0.36,
    "phone": 0.15,
    "desk": 0.75,
    "dog": 0.55,
    "cat": 0.28,
}

# Default observation TTLs (seconds) by coarse category
DEFAULT_CATEGORY_TTLS_S: Mapping[str, float] = {
    "person": 15.0,
    "face": 12.0,
    "head": 12.0,
    "pet": 15.0,
    "dog": 15.0,
    "cat": 15.0,
}


@dataclass(frozen=True)
class BoundingBox2D:
    """Normalized 2D image bounding box in ``[0.0, 1.0]`` (origin at top-left)."""

    x_min: float
    y_min: float
    x_max: float
    y_max: float

    def __post_init__(self) -> None:
        x0 = max(0.0, min(1.0, float(self.x_min)))
        y0 = max(0.0, min(1.0, float(self.y_min)))
        x1 = max(x0, min(1.0, float(self.x_max)))
        y1 = max(y0, min(1.0, float(self.y_max)))
        object.__setattr__(self, "x_min", x0)
        object.__setattr__(self, "y_min", y0)
        object.__setattr__(self, "x_max", x1)
        object.__setattr__(self, "y_max", y1)

    @property
    def center_x(self) -> float:
        return 0.5 * (self.x_min + self.x_max)

    @property
    def center_y(self) -> float:
        return 0.5 * (self.y_min + self.y_max)

    @property
    def width(self) -> float:
        return max(0.0, self.x_max - self.x_min)

    @property
    def height(self) -> float:
        return max(0.0, self.y_max - self.y_min)

    @classmethod
    def from_pixels(
        cls,
        *,
        x_min: float,
        y_min: float,
        x_max: float,
        y_max: float,
        image_width: int,
        image_height: int,
    ) -> BoundingBox2D:
        w = max(1.0, float(image_width))
        h = max(1.0, float(image_height))
        return cls(x_min=x_min / w, y_min=y_min / h, x_max=x_max / w, y_max=y_max / h)

    def to_dict(self) -> dict[str, float]:
        return {
            "x_min": round(self.x_min, 4),
            "y_min": round(self.y_min, 4),
            "x_max": round(self.x_max, 4),
            "y_max": round(self.y_max, 4),
        }


@dataclass(frozen=True)
class CameraIntrinsics:
    """Angular field-of-view model and mounting metadata for a camera/PTZ sensor."""

    hfov_deg: float = 69.0
    vfov_deg: float = 42.0
    camera_frame: str = "camera_link"
    default_range_m: float = 2.0
    min_range_m: float = 0.25
    max_range_m: float = 15.0
    mount_offset_m: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass(frozen=True)
class VisionDetection:
    """Structured camera/PTZ/person detection input ready for 3D projection."""

    object_id: str
    label: str
    bbox: BoundingBox2D
    pan_deg: float = 0.0
    tilt_deg: float = 0.0
    range_m: float | None = None
    confidence: float = 0.85
    ttl_s: float | None = None
    node_id: str = "local"
    source: str = "vision"
    observed_at: float | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProjectedDetection:
    """3D REP-103 projected detection result persisted in ``SpatialWorldStore``."""

    spatial_object: SpatialObject
    range_m: float
    range_estimated: bool
    azimuth_deg: float
    elevation_deg: float
    effective_confidence: float
    fused_with_prior: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "object": self.spatial_object.to_dict(),
            "range_m": round(self.range_m, 4),
            "range_estimated": self.range_estimated,
            "azimuth_deg": round(self.azimuth_deg, 3),
            "elevation_deg": round(self.elevation_deg, 3),
            "effective_confidence": round(self.effective_confidence, 4),
            "fused_with_prior": self.fused_with_prior,
        }


def decayed_confidence(obj: SpatialObject, *, now: float | None = None) -> float:
    """Return monotonic TTL-decayed confidence in ``[0.0, 1.0]`` (0.0 once expired)."""
    ts = time.time() if now is None else float(now)
    ttl = float(obj.ttl_s)
    if ttl <= 0.0:
        return 0.0
    age = max(0.0, ts - float(obj.observed_at))
    if age > ttl:
        return 0.0
    base = max(0.0, min(1.0, float(obj.confidence)))
    factor = max(0.0, 1.0 - (age / ttl))
    return round(base * factor, 6)


def estimate_range_from_bbox(
    label: str,
    bbox: BoundingBox2D,
    intrinsics: CameraIntrinsics,
    *,
    nominal_heights_m: Mapping[str, float] = DEFAULT_NOMINAL_HEIGHTS_M,
) -> float:
    """Estimate range in meters from apparent bounding-box height via pinhole projection."""
    norm_label = str(label or "").strip().lower()
    nominal_h = nominal_heights_m.get(norm_label)
    if nominal_h is None or bbox.height <= 0.01:
        return max(intrinsics.min_range_m, min(intrinsics.max_range_m, float(intrinsics.default_range_m)))
    half_vfov_rad = math.radians(max(5.0, min(170.0, float(intrinsics.vfov_deg)))) * 0.5
    focal_norm = 0.5 / math.tan(half_vfov_rad)
    raw_range = (float(nominal_h) * focal_norm) / max(0.02, bbox.height)
    return max(intrinsics.min_range_m, min(intrinsics.max_range_m, raw_range))


def project_detection_to_rep103(
    detection: VisionDetection,
    *,
    intrinsics: CameraIntrinsics | None = None,
) -> tuple[tuple[float, float, float], float, bool, float, float]:
    """Project one 2D bbox + PTZ pan/tilt + range into camera-frame REP-103 ``(x, y, z)``.

    Conventions:
    - ``+x`` forward, ``+y`` left, ``+z`` up (ROS REP-103, meters).
    - ``pan_deg > 0`` turns left (``+y``); ``tilt_deg > 0`` pitches up (``+z``).
    - Image bbox ``x`` increases left-to-right (so right-of-center gives negative azimuth offset)
      and ``y`` increases top-to-bottom (so below-center gives negative elevation offset).
    """
    cam = intrinsics or CameraIntrinsics()
    hfov_rad = math.radians(max(5.0, min(170.0, float(cam.hfov_deg))))
    vfov_rad = math.radians(max(5.0, min(170.0, float(cam.vfov_deg))))

    dx = detection.bbox.center_x - 0.5
    dy = detection.bbox.center_y - 0.5
    az_offset_rad = -math.atan(2.0 * dx * math.tan(hfov_rad * 0.5))
    el_offset_rad = -math.atan(2.0 * dy * math.tan(vfov_rad * 0.5))

    total_yaw_rad = math.radians(float(detection.pan_deg)) + az_offset_rad
    raw_el_rad = math.radians(float(detection.tilt_deg)) + el_offset_rad
    total_el_rad = max(-math.pi * 0.499, min(math.pi * 0.499, raw_el_rad))

    if detection.range_m is not None and float(detection.range_m) > 0.0:
        range_m = max(cam.min_range_m, min(cam.max_range_m, float(detection.range_m)))
        range_estimated = False
    else:
        range_m = estimate_range_from_bbox(detection.label, detection.bbox, cam)
        range_estimated = True

    horiz = range_m * math.cos(total_el_rad)
    x = horiz * math.cos(total_yaw_rad) + float(cam.mount_offset_m[0])
    y = horiz * math.sin(total_yaw_rad) + float(cam.mount_offset_m[1])
    z = range_m * math.sin(total_el_rad) + float(cam.mount_offset_m[2])
    return (
        (round(x, 6), round(y, 6), round(z, 6)),
        round(range_m, 4),
        range_estimated,
        round(math.degrees(total_yaw_rad), 3),
        round(math.degrees(total_el_rad), 3),
    )


class VisionSpatialBridge:
    """Projects vision/PTZ/person detections into ``SpatialWorldStore`` with TTL & confidence fusion."""

    def __init__(
        self,
        store: SpatialWorldStore,
        *,
        intrinsics: CameraIntrinsics | None = None,
        target_frame: str = "base_link",
        default_ttl_s: float = 30.0,
        estimated_range_confidence_scale: float = 0.85,
        fusion_max_distance_m: float = 1.5,
    ) -> None:
        self._store = store
        self._intrinsics = intrinsics or CameraIntrinsics()
        self._target_frame = str(target_frame or self._intrinsics.camera_frame)
        self._default_ttl_s = max(1.0, float(default_ttl_s))
        self._est_range_scale = max(0.1, min(1.0, float(estimated_range_confidence_scale)))
        self._fusion_max_dist_m = max(0.0, float(fusion_max_distance_m))

    @property
    def store(self) -> SpatialWorldStore:
        return self._store

    @property
    def intrinsics(self) -> CameraIntrinsics:
        return self._intrinsics

    @property
    def target_frame(self) -> str:
        return self._target_frame

    def _resolve_ttl(self, detection: VisionDetection) -> float:
        if detection.ttl_s is not None:
            return max(0.1, float(detection.ttl_s))
        return float(DEFAULT_CATEGORY_TTLS_S.get(detection.label.strip().lower(), self._default_ttl_s))

    def _resolve_frame_point(
        self,
        point_cam: tuple[float, float, float],
    ) -> tuple[str, tuple[float, float, float]]:
        cam_frame = self._intrinsics.camera_frame
        if self._target_frame == cam_frame:
            return cam_frame, point_cam
        transformed = self._store.transform_point(
            point_cam,
            source_frame=cam_frame,
            target_frame=self._target_frame,
        )
        if transformed is not None:
            return self._target_frame, transformed
        return cam_frame, point_cam

    def project_and_store(
        self,
        detection: VisionDetection,
        *,
        now: float | None = None,
    ) -> ProjectedDetection:
        """Project one detection to REP-103 3D, confidence-fuse with fresh prior, and persist."""
        ts = time.time() if now is None else float(now)
        obs_ts = float(detection.observed_at) if detection.observed_at is not None else ts
        pt_cam, range_m, range_estimated, az_deg, el_deg = project_detection_to_rep103(
            detection,
            intrinsics=self._intrinsics,
        )
        frame_id, (px, py, pz) = self._resolve_frame_point(pt_cam)

        raw_conf = max(0.0, min(1.0, float(detection.confidence)))
        weighted_conf = round(raw_conf * (self._est_range_scale if range_estimated else 1.0), 6)
        ttl_s = self._resolve_ttl(detection)

        existing = self._store.get_object(detection.object_id, include_stale=False, now=obs_ts)
        fused = False
        sighting_count = 1
        out_x, out_y, out_z = px, py, pz
        out_conf = weighted_conf

        if existing is not None and existing.frame_id == frame_id:
            prior_w = decayed_confidence(existing, now=obs_ts)
            dist = math.sqrt((px - existing.x) ** 2 + (py - existing.y) ** 2 + (pz - existing.z) ** 2)
            if prior_w > 0.0 and dist <= self._fusion_max_dist_m:
                total_w = prior_w + weighted_conf
                if total_w > 0.0:
                    out_x = round((prior_w * existing.x + weighted_conf * px) / total_w, 6)
                    out_y = round((prior_w * existing.y + weighted_conf * py) / total_w, 6)
                    out_z = round((prior_w * existing.z + weighted_conf * pz) / total_w, 6)
                    # Bounded confidence reinforcement from consistent repeat sighting
                    out_conf = round(min(0.99, max(weighted_conf, 1.0 - (1.0 - prior_w * 0.5) * (1.0 - weighted_conf))), 6)
                    sighting_count = int(existing.attributes.get("sighting_count") or 1) + 1
                    fused = True

        attrs: dict[str, Any] = {
            **dict(detection.attributes),
            "bbox": detection.bbox.to_dict(),
            "pan_deg": round(float(detection.pan_deg), 3),
            "tilt_deg": round(float(detection.tilt_deg), 3),
            "range_m": range_m,
            "range_estimated": range_estimated,
            "azimuth_deg": az_deg,
            "elevation_deg": el_deg,
            "sighting_count": sighting_count,
        }
        spatial_obj = SpatialObject(
            object_id=detection.object_id,
            label=detection.label,
            frame_id=frame_id,
            x=out_x,
            y=out_y,
            z=out_z,
            confidence=out_conf,
            node_id=detection.node_id,
            source=detection.source,
            ttl_s=ttl_s,
            observed_at=obs_ts,
            attributes=attrs,
        )
        self._store.upsert_object(spatial_obj)
        return ProjectedDetection(
            spatial_object=spatial_obj,
            range_m=range_m,
            range_estimated=range_estimated,
            azimuth_deg=az_deg,
            elevation_deg=el_deg,
            effective_confidence=decayed_confidence(spatial_obj, now=obs_ts),
            fused_with_prior=fused,
        )

    def ingest_batch(
        self,
        detections: Sequence[VisionDetection],
        *,
        now: float | None = None,
    ) -> list[ProjectedDetection]:
        """Project and persist a batch of detections from a single camera frame."""
        return [self.project_and_store(det, now=now) for det in detections]

    def query_visible(
        self,
        *,
        label: str | None = None,
        frame_id: str | None = None,
        min_effective_confidence: float = 0.05,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Query fresh tracked objects ranked by TTL-decayed effective confidence."""
        ts = time.time() if now is None else float(now)
        objs = self._store.list_objects(label=label, frame_id=frame_id, include_stale=False, now=ts)
        ranked: list[dict[str, Any]] = []
        for obj in objs:
            eff = decayed_confidence(obj, now=ts)
            if eff < float(min_effective_confidence):
                continue
            item = obj.to_dict(now=ts)
            item["effective_confidence"] = eff
            ranked.append(item)
        ranked.sort(key=lambda r: float(r["effective_confidence"]), reverse=True)
        return ranked

    def prune_stale(self, *, now: float | None = None) -> int:
        return self._store.prune_expired(now=now)


__all__ = [
    "DEFAULT_CATEGORY_TTLS_S",
    "DEFAULT_NOMINAL_HEIGHTS_M",
    "BoundingBox2D",
    "CameraIntrinsics",
    "ProjectedDetection",
    "VisionDetection",
    "VisionSpatialBridge",
    "decayed_confidence",
    "estimate_range_from_bbox",
    "project_detection_to_rep103",
]
