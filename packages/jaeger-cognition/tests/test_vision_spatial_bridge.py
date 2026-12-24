"""Tests for REP-103 3D vision-to-spatial projection bridge, TTL decay, and confidence fusion."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest
from jaeger_cognition import (
    BoundingBox2D,
    CameraIntrinsics,
    ProjectedDetection,
    SpatialWorldStore,
    VisionDetection,
    VisionSpatialBridge,
    decayed_confidence,
    estimate_range_from_bbox,
    project_detection_to_rep103,
)
from jaeger_contracts import TransformStamped

BRIDGE_PATH = (
    Path(__file__).resolve().parents[1] / "src" / "jaeger_cognition" / "vision_spatial_bridge.py"
)


def test_vision_spatial_bridge_uses_only_stdlib_and_cognition_contracts() -> None:
    """Verify pure stdlib + jaeger_cognition.spatial + jaeger_contracts (no numpy/cv2/PIL)."""
    tree = ast.parse(BRIDGE_PATH.read_text(encoding="utf-8"))
    disallowed = {"numpy", "cv2", "PIL", "torch", "scipy"}
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in disallowed:
                    found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in disallowed:
            found.add(node.module.split(".")[0])
    assert not found, f"Disallowed third-party imports: {sorted(found)}"


def test_rep103_projection_cardinal_pan_tilt_and_bbox_directions() -> None:
    center = BoundingBox2D(0.4, 0.4, 0.6, 0.6)
    intrinsics = CameraIntrinsics(hfov_deg=70.0, vfov_deg=44.0)

    # Straight ahead: pan=0, tilt=0, range=2.0 -> (+2.0, 0, 0)
    (x, y, z), rng, est, az, el = project_detection_to_rep103(
        VisionDetection("p1", "person", center, pan_deg=0.0, tilt_deg=0.0, range_m=2.0),
        intrinsics=intrinsics,
    )
    assert est is False and rng == pytest.approx(2.0, abs=1e-4)
    assert (x, y, z) == pytest.approx((2.0, 0.0, 0.0), abs=1e-5)
    assert az == pytest.approx(0.0, abs=1e-3) and el == pytest.approx(0.0, abs=1e-3)

    # Pan left (+90 deg) -> +y in REP-103
    (x_l, y_l, z_l), *_ = project_detection_to_rep103(
        VisionDetection("p_left", "person", center, pan_deg=90.0, tilt_deg=0.0, range_m=2.0),
        intrinsics=intrinsics,
    )
    assert (x_l, y_l, z_l) == pytest.approx((0.0, 2.0, 0.0), abs=1e-5)

    # Pan right (-90 deg) -> -y in REP-103
    (x_r, y_r, z_r), *_ = project_detection_to_rep103(
        VisionDetection("p_right", "person", center, pan_deg=-90.0, tilt_deg=0.0, range_m=2.0),
        intrinsics=intrinsics,
    )
    assert (x_r, y_r, z_r) == pytest.approx((0.0, -2.0, 0.0), abs=1e-5)

    # Tilt up (+30 deg) -> +z = r * sin(30) = 1.0, +x = r * cos(30) = sqrt(3)
    (x_u, y_u, z_u), *_ = project_detection_to_rep103(
        VisionDetection("p_up", "person", center, pan_deg=0.0, tilt_deg=30.0, range_m=2.0),
        intrinsics=intrinsics,
    )
    assert (x_u, y_u, z_u) == pytest.approx((math.sqrt(3.0), 0.0, 1.0), abs=1e-5)

    # Off-center bbox: left side of image (x < 0.5) -> +y; top of image (y < 0.5) -> +z
    top_left_box = BoundingBox2D.from_pixels(
        x_min=160, y_min=90, x_max=320, y_max=270, image_width=1280, image_height=720
    )
    (x_tl, y_tl, z_tl), *_ = project_detection_to_rep103(
        VisionDetection("obj_tl", "cup", top_left_box, pan_deg=0.0, tilt_deg=0.0, range_m=1.5),
        intrinsics=intrinsics,
    )
    assert x_tl > 0.0 and y_tl > 0.0 and z_tl > 0.0
    assert math.sqrt(x_tl**2 + y_tl**2 + z_tl**2) == pytest.approx(1.5, abs=1e-4)

    # Off-center bbox: right-bottom -> -y, -z
    bottom_right_box = BoundingBox2D(0.75, 0.70, 0.90, 0.90)
    (x_br, y_br, z_br), *_ = project_detection_to_rep103(
        VisionDetection("obj_br", "cup", bottom_right_box, pan_deg=0.0, tilt_deg=0.0, range_m=1.5),
        intrinsics=intrinsics,
    )
    assert x_br > 0.0 and y_br < 0.0 and z_br < 0.0
    assert math.sqrt(x_br**2 + y_br**2 + z_br**2) == pytest.approx(1.5, abs=1e-4)


def test_apparent_height_range_estimation_and_confidence_scaling(tmp_path: Path) -> None:
    intrinsics = CameraIntrinsics(hfov_deg=69.0, vfov_deg=42.0, min_range_m=0.25, max_range_m=12.0)
    tall_person = BoundingBox2D(0.35, 0.10, 0.65, 0.90)  # height = 0.80 (closer)
    far_person = BoundingBox2D(0.45, 0.35, 0.55, 0.65)  # height = 0.30 (farther)

    r_near = estimate_range_from_bbox("person", tall_person, intrinsics)
    r_far = estimate_range_from_bbox("person", far_person, intrinsics)
    assert intrinsics.min_range_m <= r_near < r_far <= intrinsics.max_range_m

    store = SpatialWorldStore(tmp_path / "spatial.sqlite3")
    try:
        bridge = VisionSpatialBridge(store, intrinsics=intrinsics, target_frame="camera_link")
        proj = bridge.project_and_store(
            VisionDetection("person_1", "person", tall_person, range_m=None, confidence=0.90),
            now=1000.0,
        )
        assert isinstance(proj, ProjectedDetection)
        assert proj.range_estimated is True
        assert proj.range_m == pytest.approx(r_near, abs=1e-3)
        # Estimated range discounts confidence by default 0.85 scale
        assert proj.spatial_object.confidence == pytest.approx(0.90 * 0.85, abs=1e-5)
    finally:
        store.close()


def test_tf_projection_into_base_link_and_map_frames(tmp_path: Path) -> None:
    store = SpatialWorldStore(tmp_path / "spatial_tf.sqlite3")
    try:
        # Camera mounted 0.15m forward, 0.40m above base_link, rotated 90 deg yaw (+pi/2)
        store.set_transform(
            TransformStamped(
                parent_frame="base_link",
                child_frame="camera_link",
                x=0.15,
                y=0.0,
                z=0.40,
                yaw=math.pi / 2.0,
            )
        )
        # base_link at (3.0, 1.0, 0.0) in map frame
        store.set_transform(
            TransformStamped(
                parent_frame="map",
                child_frame="base_link",
                x=3.0,
                y=1.0,
                z=0.0,
            )
        )

        bridge = VisionSpatialBridge(
            store,
            intrinsics=CameraIntrinsics(camera_frame="camera_link"),
            target_frame="map",
        )
        # 2.0m straight ahead of camera_link -> (0.15, 2.0, 0.40) in base_link -> (3.15, 3.0, 0.40) in map
        proj = bridge.project_and_store(
            VisionDetection(
                object_id="owner_01",
                label="person",
                bbox=BoundingBox2D(0.4, 0.2, 0.6, 0.8),
                pan_deg=0.0,
                tilt_deg=0.0,
                range_m=2.0,
                confidence=0.92,
            ),
            now=5000.0,
        )
        obj = proj.spatial_object
        assert obj.frame_id == "map"
        assert (obj.x, obj.y, obj.z) == pytest.approx((3.15, 3.0, 0.40), abs=1e-4)
        stored = store.get_object("owner_01", now=5000.0)
        assert stored is not None and stored.frame_id == "map"
    finally:
        store.close()


def test_ttl_decay_confidence_weighting_fusion_and_pruning(tmp_path: Path) -> None:
    store = SpatialWorldStore(tmp_path / "spatial_ttl.sqlite3")
    try:
        bridge = VisionSpatialBridge(
            store,
            intrinsics=CameraIntrinsics(camera_frame="base_link"),
            target_frame="base_link",
            fusion_max_distance_m=1.5,
        )
        t0 = 10_000.0

        # Sighting 1 at x=2.0m, confidence=0.80, ttl=10.0s
        p1 = bridge.project_and_store(
            VisionDetection(
                object_id="person_alice",
                label="person",
                bbox=BoundingBox2D(0.45, 0.2, 0.55, 0.8),
                range_m=2.0,
                confidence=0.80,
                ttl_s=10.0,
            ),
            now=t0,
        )
        assert p1.fused_with_prior is False
        assert p1.spatial_object.x == pytest.approx(2.0, abs=1e-4)

        # Mid-TTL check (t0 + 5s): decayed confidence is exactly half of base confidence
        assert decayed_confidence(p1.spatial_object, now=t0 + 5.0) == pytest.approx(0.40, abs=1e-5)

        # Sighting 2 at t0 + 5s at x=2.4m with higher confidence=0.90 -> confidence-weighted blend
        # prior_w = 0.40, new_w = 0.90 -> blended_x = (0.40*2.0 + 0.90*2.4) / 1.30 = 2.276923
        p2 = bridge.project_and_store(
            VisionDetection(
                object_id="person_alice",
                label="person",
                bbox=BoundingBox2D(0.45, 0.2, 0.55, 0.8),
                range_m=2.4,
                confidence=0.90,
                ttl_s=10.0,
            ),
            now=t0 + 5.0,
        )
        assert p2.fused_with_prior is True
        assert p2.spatial_object.x == pytest.approx((0.40 * 2.0 + 0.90 * 2.4) / 1.30, abs=1e-4)
        assert p2.spatial_object.attributes["sighting_count"] == 2
        assert p2.spatial_object.confidence >= 0.90

        # Add a second lower-confidence object with shorter TTL
        bridge.ingest_batch(
            [
                VisionDetection(
                    object_id="mug_desk",
                    label="cup",
                    bbox=BoundingBox2D(0.4, 0.4, 0.6, 0.6),
                    range_m=1.0,
                    confidence=0.50,
                    ttl_s=4.0,
                )
            ],
            now=t0 + 5.0,
        )

        # At t0 + 7s: both visible, person_alice ranks above mug_desk
        vis = bridge.query_visible(now=t0 + 7.0)
        assert [v["object_id"] for v in vis] == ["person_alice", "mug_desk"]
        assert vis[0]["effective_confidence"] > vis[1]["effective_confidence"]

        # At t0 + 10s: mug_desk (ttl=4s from t0+5) is expired and excluded; person_alice still fresh
        vis_after_mug = bridge.query_visible(now=t0 + 10.0)
        assert [v["object_id"] for v in vis_after_mug] == ["person_alice"]

        # Prune expired removes mug_desk from SQLite cleanly
        pruned = bridge.prune_stale(now=t0 + 10.0)
        assert pruned == 1

        # At t0 + 20s: person_alice is also expired -> query_visible is empty, decayed_confidence == 0.0
        assert decayed_confidence(p2.spatial_object, now=t0 + 20.0) == 0.0
        assert bridge.query_visible(now=t0 + 20.0) == []

        # New sighting after expiry replaces cleanly without fusing with stale ghost
        p3 = bridge.project_and_store(
            VisionDetection(
                object_id="person_alice",
                label="person",
                bbox=BoundingBox2D(0.45, 0.2, 0.55, 0.8),
                range_m=5.0,
                confidence=0.85,
                ttl_s=10.0,
            ),
            now=t0 + 25.0,
        )
        assert p3.fused_with_prior is False
        assert p3.spatial_object.x == pytest.approx(5.0, abs=1e-4)
        assert p3.spatial_object.attributes["sighting_count"] == 1
    finally:
        store.close()
