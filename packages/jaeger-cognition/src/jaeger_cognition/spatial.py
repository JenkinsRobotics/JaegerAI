"""REP-103 3D Spatial World Model: TF transform tree, TTL-decaying tracked objects, and landmarks.

Pure Python + embedded SQLite WAL (zero external daemons, zero numpy required).
Follows ROS REP-103 conventions (x forward, y left, z up in meters; roll/pitch/yaw in radians)
and guarantees stale object observations are explicitly flagged and excluded from current
queries by default so outdated facts are never mistaken for live physical state.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Mapping

from jaeger_contracts import SpatialObject, TransformStamped


def _rpy_to_matrix(roll: float, pitch: float, yaw: float) -> tuple[tuple[float, float, float], ...]:
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    return (
        (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
        (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
        (-sp, cp * sr, cp * cr),
    )


def _matrix_to_rpy(r: tuple[tuple[float, float, float], ...]) -> tuple[float, float, float]:
    sp = max(-1.0, min(1.0, -r[2][0]))
    pitch = math.asin(sp)
    if abs(math.cos(pitch)) > 1e-6:
        roll = math.atan2(r[2][1], r[2][2])
        yaw = math.atan2(r[1][0], r[0][0])
    else:
        roll = 0.0
        yaw = math.atan2(-r[0][1], r[1][1])
    return (roll, pitch, yaw)


def _mat_mul(
    a: tuple[tuple[float, float, float], ...],
    b: tuple[tuple[float, float, float], ...],
) -> tuple[tuple[float, float, float], ...]:
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3))
        for i in range(3)
    )


def _mat_vec(r: tuple[tuple[float, float, float], ...], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        r[0][0] * v[0] + r[0][1] * v[1] + r[0][2] * v[2],
        r[1][0] * v[0] + r[1][1] * v[1] + r[1][2] * v[2],
        r[2][0] * v[0] + r[2][1] * v[1] + r[2][2] * v[2],
    )


def _mat_transpose(r: tuple[tuple[float, float, float], ...]) -> tuple[tuple[float, float, float], ...]:
    return (
        (r[0][0], r[1][0], r[2][0]),
        (r[0][1], r[1][1], r[2][1]),
        (r[0][2], r[1][2], r[2][2]),
    )


def _compose_rt(
    r1: tuple[tuple[float, float, float], ...],
    t1: tuple[float, float, float],
    r2: tuple[tuple[float, float, float], ...],
    t2: tuple[float, float, float],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]]:
    r = _mat_mul(r1, r2)
    rt2 = _mat_vec(r1, t2)
    t = (t1[0] + rt2[0], t1[1] + rt2[1], t1[2] + rt2[2])
    return r, t


def _invert_rt(
    r: tuple[tuple[float, float, float], ...],
    t: tuple[float, float, float],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[float, float, float]]:
    rt = _mat_transpose(r)
    inv_t = _mat_vec(rt, (-t[0], -t[1], -t[2]))
    return rt, inv_t


class SpatialWorldStore:
    """Persistent REP-103 TF tree, TTL-decaying tracked objects, and room landmarks."""

    def __init__(self, db_path: Path | str) -> None:
        self._lock = threading.RLock()
        self._db_path = Path(db_path).expanduser()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), timeout=5.0, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._init_schema()
        self._map_meta: dict[str, Any] = {
            "resolution_m": 0.05,
            "width": 0,
            "height": 0,
            "origin": {"x": 0.0, "y": 0.0, "yaw": 0.0},
            "updated_at": None,
        }

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tf_edges (
                    parent_frame TEXT NOT NULL,
                    child_frame TEXT NOT NULL,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    z REAL NOT NULL,
                    roll REAL NOT NULL,
                    pitch REAL NOT NULL,
                    yaw REAL NOT NULL,
                    ts_wall REAL NOT NULL,
                    PRIMARY KEY (parent_frame, child_frame)
                );
                CREATE TABLE IF NOT EXISTS spatial_objects (
                    object_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    frame_id TEXT NOT NULL,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    z REAL NOT NULL,
                    confidence REAL NOT NULL,
                    node_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    ttl_s REAL NOT NULL,
                    observed_at REAL NOT NULL,
                    attributes_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS landmarks (
                    name TEXT PRIMARY KEY,
                    frame_id TEXT NOT NULL,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    z REAL NOT NULL,
                    yaw REAL NOT NULL,
                    notes TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- TF transform tree -------------------------------------------------

    def set_transform(self, tf: TransformStamped) -> TransformStamped:
        """Insert or update a directed parent->child rigid transform."""
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO tf_edges
                (parent_frame, child_frame, x, y, z, roll, pitch, yaw, ts_wall)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tf.parent_frame,
                    tf.child_frame,
                    float(tf.x),
                    float(tf.y),
                    float(tf.z),
                    float(tf.roll),
                    float(tf.pitch),
                    float(tf.yaw),
                    float(tf.ts_wall),
                ),
            )
            self._conn.commit()
        return tf

    def list_transforms(self) -> list[TransformStamped]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT parent_frame, child_frame, x, y, z, roll, pitch, yaw, ts_wall FROM tf_edges"
            ).fetchall()
        return [
            TransformStamped(
                parent_frame=r[0],
                child_frame=r[1],
                x=float(r[2]),
                y=float(r[3]),
                z=float(r[4]),
                roll=float(r[5]),
                pitch=float(r[6]),
                yaw=float(r[7]),
                ts_wall=float(r[8]),
            )
            for r in rows
        ]

    def lookup_transform(self, target_frame: str, source_frame: str) -> TransformStamped | None:
        """Compute rigid transform mapping points in ``source_frame`` into ``target_frame``."""
        if target_frame == source_frame:
            return TransformStamped(parent_frame=target_frame, child_frame=source_frame)

        edges = self.list_transforms()
        # Build bidirectional adjacency where edge (u -> v) holds T_u_v mapping v-coords into u-coords.
        adj: dict[str, list[tuple[str, tuple[tuple[float, float, float], ...], tuple[float, float, float], float]]] = {}
        for tf in edges:
            r = _rpy_to_matrix(tf.roll, tf.pitch, tf.yaw)
            t = (tf.x, tf.y, tf.z)
            # parent -> child: T_parent_child maps child points into parent frame
            adj.setdefault(tf.parent_frame, []).append((tf.child_frame, r, t, tf.ts_wall))
            inv_r, inv_t = _invert_rt(r, t)
            adj.setdefault(tf.child_frame, []).append((tf.parent_frame, inv_r, inv_t, tf.ts_wall))

        # BFS from target_frame to source_frame accumulating T_target_current
        ident_r: tuple[tuple[float, float, float], ...] = (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        )
        queue: deque[
            tuple[str, tuple[tuple[float, float, float], ...], tuple[float, float, float], float]
        ] = deque([(target_frame, ident_r, (0.0, 0.0, 0.0), time.time())])
        visited = {target_frame}

        while queue:
            curr, cur_r, cur_t, oldest_ts = queue.popleft()
            for nxt, step_r, step_t, step_ts in adj.get(curr, ()):
                if nxt in visited:
                    continue
                nxt_r, nxt_t = _compose_rt(cur_r, cur_t, step_r, step_t)
                ts_out = min(oldest_ts, step_ts)
                if nxt == source_frame:
                    roll, pitch, yaw = _matrix_to_rpy(nxt_r)
                    return TransformStamped(
                        parent_frame=target_frame,
                        child_frame=source_frame,
                        x=round(nxt_t[0], 6),
                        y=round(nxt_t[1], 6),
                        z=round(nxt_t[2], 6),
                        roll=round(roll, 6),
                        pitch=round(pitch, 6),
                        yaw=round(yaw, 6),
                        ts_wall=ts_out,
                    )
                visited.add(nxt)
                queue.append((nxt, nxt_r, nxt_t, ts_out))
        return None

    def transform_point(
        self,
        point: tuple[float, float, float],
        *,
        source_frame: str,
        target_frame: str,
    ) -> tuple[float, float, float] | None:
        tf = self.lookup_transform(target_frame, source_frame)
        if tf is None:
            return None
        r = _rpy_to_matrix(tf.roll, tf.pitch, tf.yaw)
        rp = _mat_vec(r, (float(point[0]), float(point[1]), float(point[2])))
        return (round(rp[0] + tf.x, 6), round(rp[1] + tf.y, 6), round(rp[2] + tf.z, 6))

    # -- Tracked objects with TTL decay ------------------------------------

    def upsert_object(self, obj: SpatialObject) -> SpatialObject:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO spatial_objects
                (object_id, label, frame_id, x, y, z, confidence, node_id, source, ttl_s, observed_at, attributes_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obj.object_id,
                    obj.label,
                    obj.frame_id,
                    float(obj.x),
                    float(obj.y),
                    float(obj.z),
                    float(obj.confidence),
                    obj.node_id,
                    obj.source,
                    float(obj.ttl_s),
                    float(obj.observed_at),
                    json.dumps(dict(obj.attributes), separators=(",", ":")),
                ),
            )
            self._conn.commit()
        return obj

    def _row_to_object(self, row: tuple[Any, ...]) -> SpatialObject:
        return SpatialObject(
            object_id=row[0],
            label=row[1],
            frame_id=row[2],
            x=float(row[3]),
            y=float(row[4]),
            z=float(row[5]),
            confidence=float(row[6]),
            node_id=row[7],
            source=row[8],
            ttl_s=float(row[9]),
            observed_at=float(row[10]),
            attributes=json.loads(row[11] or "{}"),
        )

    def get_object(
        self,
        object_id: str,
        *,
        include_stale: bool = False,
        now: float | None = None,
    ) -> SpatialObject | None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT object_id, label, frame_id, x, y, z, confidence, node_id, source, ttl_s, observed_at, attributes_json "
                "FROM spatial_objects WHERE object_id = ?",
                (object_id,),
            ).fetchone()
        if row is None:
            return None
        obj = self._row_to_object(row)
        if not include_stale and obj.is_stale(now=ts):
            return None
        return obj

    def list_objects(
        self,
        *,
        label: str | None = None,
        frame_id: str | None = None,
        include_stale: bool = False,
        now: float | None = None,
    ) -> list[SpatialObject]:
        ts = time.time() if now is None else float(now)
        clauses: list[str] = []
        params: list[Any] = []
        if label:
            clauses.append("label = ?")
            params.append(label)
        if frame_id:
            clauses.append("frame_id = ?")
            params.append(frame_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                "SELECT object_id, label, frame_id, x, y, z, confidence, node_id, source, ttl_s, observed_at, attributes_json "
                f"FROM spatial_objects{where} ORDER BY observed_at DESC",
                params,
            ).fetchall()
        objs = [self._row_to_object(r) for r in rows]
        if not include_stale:
            objs = [o for o in objs if not o.is_stale(now=ts)]
        return objs

    def prune_expired(self, *, now: float | None = None) -> int:
        ts = time.time() if now is None else float(now)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM spatial_objects WHERE (? - observed_at) > ttl_s",
                (ts,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    # -- Named landmarks & map metadata ------------------------------------

    def set_landmark(
        self,
        name: str,
        *,
        frame_id: str = "map",
        x: float = 0.0,
        y: float = 0.0,
        z: float = 0.0,
        yaw: float = 0.0,
        notes: str = "",
    ) -> dict[str, Any]:
        ts = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO landmarks (name, frame_id, x, y, z, yaw, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (name, frame_id, float(x), float(y), float(z), float(yaw), str(notes), ts),
            )
            self._conn.commit()
        return {
            "name": name,
            "frame_id": frame_id,
            "position": {"x": float(x), "y": float(y), "z": float(z)},
            "yaw": float(yaw),
            "notes": notes,
            "updated_at": ts,
        }

    def list_landmarks(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, frame_id, x, y, z, yaw, notes, updated_at FROM landmarks ORDER BY name"
            ).fetchall()
        return [
            {
                "name": r[0],
                "frame_id": r[1],
                "position": {"x": float(r[2]), "y": float(r[3]), "z": float(r[4])},
                "yaw": float(r[5]),
                "notes": r[6],
                "updated_at": float(r[7]),
            }
            for r in rows
        ]

    def set_map_metadata(self, meta: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._map_meta = {**self._map_meta, **dict(meta), "updated_at": time.time()}
            return dict(self._map_meta)

    def snapshot(self, *, include_stale: bool = False, now: float | None = None) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        all_objs = self.list_objects(include_stale=True, now=ts)
        fresh = [o for o in all_objs if not o.is_stale(now=ts)]
        stale_count = len(all_objs) - len(fresh)
        shown = all_objs if include_stale else fresh
        return {
            "transforms": [tf.to_dict() for tf in self.list_transforms()],
            "objects": [o.to_dict(now=ts) for o in shown],
            "fresh_object_count": len(fresh),
            "stale_object_count": stale_count,
            "landmarks": self.list_landmarks(),
            "map_metadata": dict(self._map_meta),
        }


__all__ = ["SpatialWorldStore"]
