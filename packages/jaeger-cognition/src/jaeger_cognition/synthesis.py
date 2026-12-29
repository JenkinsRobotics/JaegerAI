"""Persistent Multi-Factor Relationship Graph & Predictive Thought Synthesis Engine.

Moves Jaeger beyond reactive single-turn chat into a persistent, non-turn-based cognitive
system that builds an evolving graph of projects, people, devices, habits, goals, and
constraints — and synthesizes proactive, multi-factor intersecting predictions of what the
owner will need next.

All state lives in embedded SQLite WAL (zero external daemons, zero cloud dependency).
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import logging
logger = logging.getLogger(__name__)

__all__ = ["CognitiveGraphEngine"]


def _time_bucket(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


class CognitiveGraphEngine:
    """SQLite WAL relationship graph + multi-factor intersecting prediction synthesizer."""

    def __init__(self, state_dir: Path) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "cognition_graph.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cognition_nodes (
                    node_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    label TEXT NOT NULL,
                    salience REAL NOT NULL DEFAULT 0.5,
                    attributes_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cognition_nodes_kind
                    ON cognition_nodes(kind, salience DESC);

                CREATE TABLE IF NOT EXISTS cognition_edges (
                    src_id TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    dst_id TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 0.6,
                    evidence TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (src_id, relation, dst_id)
                );
                CREATE INDEX IF NOT EXISTS idx_cognition_edges_dst
                    ON cognition_edges(dst_id, relation);

                CREATE TABLE IF NOT EXISTS cognition_thoughts (
                    thought_id TEXT PRIMARY KEY,
                    dedupe_key TEXT UNIQUE,
                    title TEXT NOT NULL,
                    recommendation TEXT NOT NULL,
                    factors_json TEXT NOT NULL DEFAULT '[]',
                    confidence REAL NOT NULL DEFAULT 0.5,
                    urgency REAL NOT NULL DEFAULT 0.3,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cognition_thoughts_status
                    ON cognition_thoughts(status, urgency DESC, confidence DESC);
                """
            )

    def upsert_node(
        self,
        *,
        node_id: str,
        kind: str,
        label: str,
        salience: float = 0.6,
        attributes: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert or reinforce a semantic entity node (project, goal, habit, device, person, artifact)."""
        nid = (node_id or "").strip().lower()[:96]
        if not nid:
            raise ValueError("node_id is required")
        clean_kind = (kind or "concept").strip().lower()[:32]
        clean_label = (label or nid).strip()[:160]
        sal = max(0.05, min(1.0, float(salience)))
        now = time.time()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT attributes_json, salience, created_at FROM cognition_nodes WHERE node_id = ?",
                (nid,),
            ).fetchone()
            merged_attrs: dict[str, Any] = {}
            if existing is not None:
                try:
                    merged_attrs = json.loads(existing["attributes_json"] or "{}")
                except Exception as exc:  # noqa: BLE001
                    logger.debug("upsert_node: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    merged_attrs = {}
                # Reinforce salience slightly on repeated observation
                sal = max(sal, min(1.0, float(existing["salience"]) * 0.92 + 0.12))
                created_at = float(existing["created_at"])
            else:
                created_at = now
            if attributes:
                merged_attrs.update(dict(attributes))
            conn.execute(
                """
                INSERT INTO cognition_nodes(node_id, kind, label, salience, attributes_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(node_id) DO UPDATE SET
                    kind = excluded.kind,
                    label = excluded.label,
                    salience = excluded.salience,
                    attributes_json = excluded.attributes_json,
                    updated_at = excluded.updated_at
                """,
                (nid, clean_kind, clean_label, sal, json.dumps(merged_attrs, ensure_ascii=False), created_at, now),
            )
        return {
            "node_id": nid,
            "kind": clean_kind,
            "label": clean_label,
            "salience": round(sal, 3),
            "attributes": merged_attrs,
            "updated_at": now,
        }

    def link(
        self,
        *,
        src_id: str,
        relation: str,
        dst_id: str,
        weight: float = 0.7,
        evidence: str = "",
    ) -> dict[str, Any]:
        """Create or reinforce a directed relationship between two nodes."""
        s = (src_id or "").strip().lower()[:96]
        r = (relation or "relates_to").strip().lower()[:48]
        d = (dst_id or "").strip().lower()[:96]
        if not s or not d:
            raise ValueError("src_id and dst_id are required")
        w = max(0.05, min(1.0, float(weight)))
        ev = (evidence or "").strip()[:280]
        now = time.time()
        with self._lock, self._connect() as conn:
            prev = conn.execute(
                "SELECT weight FROM cognition_edges WHERE src_id = ? AND relation = ? AND dst_id = ?",
                (s, r, d),
            ).fetchone()
            if prev is not None:
                w = max(w, min(1.0, float(prev["weight"]) * 0.9 + 0.12))
            conn.execute(
                """
                INSERT INTO cognition_edges(src_id, relation, dst_id, weight, evidence, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(src_id, relation, dst_id) DO UPDATE SET
                    weight = excluded.weight,
                    evidence = CASE WHEN excluded.evidence != '' THEN excluded.evidence ELSE cognition_edges.evidence END,
                    updated_at = excluded.updated_at
                """,
                (s, r, d, w, ev, now),
            )
        return {"src_id": s, "relation": r, "dst_id": d, "weight": round(w, 3), "evidence": ev, "updated_at": now}

    def query_graph(self, *, query: str = "", kind: str | None = None, limit: int = 25) -> dict[str, Any]:
        """Inspect nodes and their connecting edges."""
        q = (query or "").strip().lower()
        lim = max(1, min(int(limit), 100))
        with self._lock, self._connect() as conn:
            clauses: list[str] = []
            params: list[Any] = []
            if kind:
                clauses.append("kind = ?")
                params.append(kind.strip().lower())
            if q:
                clauses.append("(LOWER(node_id) LIKE ? OR LOWER(label) LIKE ? OR LOWER(attributes_json) LIKE ?)")
                like = f"%{q}%"
                params.extend([like, like, like])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            node_rows = conn.execute(
                f"SELECT * FROM cognition_nodes {where} ORDER BY salience DESC, updated_at DESC LIMIT ?",
                (*params, lim),
            ).fetchall()
            node_ids = [r["node_id"] for r in node_rows]
            edges: list[dict[str, Any]] = []
            if node_ids:
                ph = ",".join("?" for _ in node_ids)
                edge_rows = conn.execute(
                    f"SELECT * FROM cognition_edges WHERE src_id IN ({ph}) OR dst_id IN ({ph}) ORDER BY weight DESC LIMIT 80",
                    (*node_ids, *node_ids),
                ).fetchall()
                edges = [dict(er) for er in edge_rows]
        nodes: list[dict[str, Any]] = []
        for nr in node_rows:
            item = dict(nr)
            try:
                item["attributes"] = json.loads(item.pop("attributes_json", "{}") or "{}")
            except Exception as exc:  # noqa: BLE001
                logger.debug("query_graph: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                item["attributes"] = {}
            nodes.append(item)
        return {"ok": True, "nodes": nodes, "edges": edges}

    def synthesize_predictions(self, *, context: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """Synthesize predictive thoughts by intersecting graph relationships with live multi-factor signals.

        Intersecting factors considered:
        - Time-of-day / temporal window (`morning` / `afternoon` / `evening` / `night`)
        - High-salience goals & projects + `blocks` / `depends_on` / `prepares_for` edges
        - Live system & environment signals (RAM pressure, unread peer-agent messages, deadlines)
        - Owner affect / energy context (high-focus vs low-friction recommendations)
        """
        ctx = dict(context or {})
        now = time.time()
        dt = datetime.now()
        bucket = str(ctx.get("time_bucket") or _time_bucket(dt.hour))
        pressure = str(ctx.get("pressure_level") or "nominal").lower()
        unread_peers = int(ctx.get("unread_peer_messages") or 0)
        owner_energy = str(ctx.get("owner_energy") or "unknown").lower()

        candidates: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            nodes = {
                r["node_id"]: {
                    **dict(r),
                    "attributes": json.loads(r["attributes_json"] or "{}"),
                }
                for r in conn.execute("SELECT * FROM cognition_nodes ORDER BY salience DESC LIMIT 120").fetchall()
            }
            edges = [dict(r) for r in conn.execute("SELECT * FROM cognition_edges ORDER BY weight DESC LIMIT 200").fetchall()]

        # 1. Intersecting blockers: node A `blocks` high-salience goal/project B
        for e in edges:
            if e["relation"] not in ("blocks", "depends_on"):
                continue
            src = nodes.get(e["src_id"])
            dst = nodes.get(e["dst_id"])
            if not src or not dst:
                continue
            blocker, blocked = (src, dst) if e["relation"] == "blocks" else (dst, src)
            if blocker["attributes"].get("status") in ("done", "completed"):
                continue
            recency = math.exp(-max(0.0, now - float(blocked["updated_at"])) / (86400.0 * 7.0))
            factors = [
                f"graph:{e['relation']}",
                f"salience:{round(float(blocked['salience']), 2)}",
                f"time:{bucket}",
            ]
            if blocked["attributes"].get("due_soon"):
                factors.append("deadline:soon")
            conf = min(0.96, 0.48 + float(e["weight"]) * 0.25 + float(blocked["salience"]) * 0.2 * recency)
            urg = min(0.95, 0.35 + (0.3 if blocked["attributes"].get("due_soon") else 0.0) + float(e["weight"]) * 0.25)
            # Reported low energy lowers intrusive urgency unless a deadline is imminent.
            if owner_energy == "low" and not blocked["attributes"].get("due_soon"):
                urg = max(0.15, urg - 0.18)
            candidates.append({
                "dedupe_key": f"blocker:{blocker['node_id']}->{blocked['node_id']}",
                "title": f"Unblock {blocked['label']} via {blocker['label']}",
                "recommendation": (
                    f"'{blocker['label']}' currently blocks '{blocked['label']}'. "
                    + ("Prepare a low-friction checklist for morning." if owner_energy == "low" else "Prioritize resolving this dependency next.")
                ),
                "factors": factors,
                "confidence": round(conf, 3),
                "urgency": round(urg, 3),
            })

        # 2. Time-of-day habit / routine intersections (`preferred_window` attribute matches current bucket)
        for nid, node in nodes.items():
            pref = str(node["attributes"].get("preferred_window") or "").lower()
            if pref and pref == bucket and node["attributes"].get("status") not in ("done", "paused"):
                factors = [f"time:{bucket}", f"habit:{node['kind']}", f"energy:{owner_energy}"]
                candidates.append({
                    "dedupe_key": f"window:{bucket}:{nid}",
                    "title": f"{bucket.title()} window: {node['label']}",
                    "recommendation": f"Current {bucket} window aligns with '{node['label']}' — ready to assist or run prep.",
                    "factors": factors,
                    "confidence": round(min(0.92, 0.55 + float(node["salience"]) * 0.35), 3),
                    "urgency": round(0.42 if owner_energy != "low" else 0.25, 3),
                })

        # 3. Cross-system intersection: unread peer agent messages + active projects
        if unread_peers > 0:
            candidates.append({
                "dedupe_key": "peer_bus:unread",
                "title": f"{unread_peers} unread peer-agent coordination message(s)",
                "recommendation": "Review `agent_bus(action='inbox')` to sync with peer coding/subagents and acknowledge handoffs.",
                "factors": [f"agent_bus:unread={unread_peers}", f"time:{bucket}"],
                "confidence": 0.95,
                "urgency": 0.72,
            })

        # 4. System resource intersection: elevated memory pressure
        if pressure in ("high", "critical"):
            candidates.append({
                "dedupe_key": f"sys_pressure:{pressure}",
                "title": f"Mac memory pressure is {pressure}",
                "recommendation": "Unload idle local models or defer heavy indexing until RAM pressure returns to nominal.",
                "factors": [f"system:pressure={pressure}", f"time:{bucket}"],
                "confidence": 0.92,
                "urgency": 0.85 if pressure == "critical" else 0.65,
            })

        # Persist synthesized thoughts into SQLite WAL (idempotent by dedupe_key)
        saved: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            for c in candidates:
                tid = f"th_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """
                    INSERT INTO cognition_thoughts(
                        thought_id, dedupe_key, title, recommendation, factors_json,
                        confidence, urgency, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                    ON CONFLICT(dedupe_key) DO UPDATE SET
                        title = excluded.title,
                        recommendation = excluded.recommendation,
                        factors_json = excluded.factors_json,
                        confidence = excluded.confidence,
                        urgency = excluded.urgency,
                        updated_at = excluded.updated_at
                    """,
                    (
                        tid,
                        c["dedupe_key"],
                        c["title"],
                        c["recommendation"],
                        json.dumps(c["factors"], ensure_ascii=False),
                        c["confidence"],
                        c["urgency"],
                        now,
                        now,
                    ),
                )
            rows = conn.execute(
                """
                SELECT * FROM cognition_thoughts
                 WHERE status = 'active'
                 ORDER BY (urgency * 0.6 + confidence * 0.4) DESC, updated_at DESC
                 LIMIT 20
                """
            ).fetchall()
            for r in rows:
                item = dict(r)
                item["factors"] = json.loads(item.pop("factors_json", "[]") or "[]")
                saved.append(item)
        return saved

    def list_predictions(self, *, status: str = "active", limit: int = 15) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 100))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM cognition_thoughts
                 WHERE status = ?
                 ORDER BY (urgency * 0.6 + confidence * 0.4) DESC, updated_at DESC
                 LIMIT ?
                """,
                (status.strip(), lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["factors"] = json.loads(item.pop("factors_json", "[]") or "[]")
            out.append(item)
        return out

    def resolve_thought(self, thought_id: str, *, status: str = "acted") -> dict[str, Any] | None:
        clean_status = status if status in ("acted", "dismissed", "surfaced", "active") else "acted"
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM cognition_thoughts WHERE thought_id = ?", (thought_id,)).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE cognition_thoughts SET status = ?, updated_at = ? WHERE thought_id = ?",
                (clean_status, now, thought_id),
            )
            item = dict(row) | {"status": clean_status, "updated_at": now}
            item["factors"] = json.loads(item.pop("factors_json", "[]") or "[]")
            return item
