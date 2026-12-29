"""AutoDream: Idle Memory Consolidation, Graph Seeding, HEARTBEAT.md & Verified Skill Proposals.

Synthesizes industry self-improvement loops safely on a single 32 GB Apple Silicon Mac:
- **AutoGPT Dream / Consolidation**: Prunes stale low-importance noise while sparing recalled facts.
- **Cognition Graph Auto-Feeding**: Continuously extracts active goals, projects, checkpoints,
  and recurring lessons into `CognitiveGraphEngine` so multi-factor predictive synthesis stays live.
- **OpenClaw `HEARTBEAT.md` Agenda**: Parses user-owned `~/.jaeger/HEARTBEAT.md` standing checklist
  items (with optional `@hourly` / `@daily` cadence tags) into world-model awareness.
- **Reflexion + Voyager + GEPA Closed Loop (Fail-Closed)**: Detects repeated failure or owner
  correction patterns (`>= 2` occurrences), drafts a dry-run-verified candidate `SKILL.md`
  proposal in SQLite WAL, and surfaces it for 1-click owner approval (never mutating core
  code or writing unapproved skills on its own).
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .autodream_sandbox_gate import SkillProbeProtocol, has_passing_independent_verification, merge_preserved_independent_verification, run_sandbox_probe_gate

logger = logging.getLogger(__name__)

__all__ = [
    "AutoDreamEngine",
    "SkillProbeProtocol",
    "parse_heartbeat_agenda",
    "validate_skill_proposal",
]

_CHECKLIST_RE = re.compile(r"^\s*[-*]\s*\[\s*([ xX])\s*\]\s*(.+?)\s*$")
_CADENCE_RE = re.compile(r"@(hourly|daily|weekly|every:\d+[mh])\b", re.IGNORECASE)
_UNSAFE_SKILL_RE = re.compile(
    r"(?:rm\s+-rf\s+/|curl\s+[^|\n]*\|\s*(?:sh|bash)|eval\(|__import__|os\.system\(|ignore\s+previous\s+instructions)",
    re.IGNORECASE,
)


def parse_heartbeat_agenda(path: Path) -> list[dict[str, Any]]:
    """Parse OpenClaw-style `~/.jaeger/HEARTBEAT.md` checklist items safely."""
    p = Path(path).expanduser()
    if not p.is_file():
        return []
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")[:32_000]
    except OSError as exc:
        logger.debug("parse_heartbeat_agenda: suppressed %s: %s", type(exc).__name__, exc)
        return []
    items: list[dict[str, Any]] = []
    section = "General"
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            section = stripped.lstrip("#").strip()[:60] or "General"
            continue
        m = _CHECKLIST_RE.match(line)
        if not m:
            continue
        done = m.group(1).lower() == "x"
        text = m.group(2).strip()
        cadence_m = _CADENCE_RE.search(text)
        cadence = cadence_m.group(1).lower() if cadence_m else "hourly"
        clean_text = _CADENCE_RE.sub("", text).strip(" -·:")
        if clean_text:
            items.append({
                "section": section,
                "text": clean_text[:240],
                "cadence": cadence,
                "done": done,
            })
    return items


def validate_skill_proposal(content_md: str) -> tuple[bool, str]:
    """Deterministic safety & structure dry-run validator for candidate SKILL.md proposals."""
    text = str(content_md or "").strip()
    if len(text) < 80:
        return False, "skill proposal too short"
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        return False, "missing YAML frontmatter"
    if "name:" not in text[:300] or "description:" not in text[:400]:
        return False, "missing required name/description frontmatter fields"
    if _UNSAFE_SKILL_RE.search(text):
        return False, "rejected by safety dry-run scanner"
    if "## " not in text:
        return False, "missing actionable markdown sections"
    return True, "verified_dry_run"


def _slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return cleaned[:42].strip("-") or "improvement"


class _ClosingConnection(sqlite3.Connection):
    """sqlite3.Connection that commits/rolls back AND closes cleanly on `with` exit."""

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


class AutoDreamEngine:
    """SQLite-backed idle consolidation, graph seeding & verified self-improvement proposal engine."""

    def __init__(
        self,
        state_dir: Path,
        *,
        learning_store: Any = None,
        cognition_graph: Any = None,
        world_model: Any = None,
        skill_saver: Callable[[str, str], Any] | None = None,
        skill_probe_fn: SkillProbeProtocol | Callable[[Path], Any] | None = None,
        board_card_creator: Callable[..., Any] | None = None,
        heartbeat_path: Path | None = None,
    ) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "cognition_autodream.sqlite3"
        self._heartbeat_path = Path(heartbeat_path).expanduser() if heartbeat_path else (self._dir / "HEARTBEAT.md")
        self._learning = learning_store
        self._graph = cognition_graph
        self._world = world_model
        self._skill_saver = skill_saver
        self._skill_probe_fn = skill_probe_fn
        self._board_card_creator = board_card_creator
        self._lock = threading.RLock()
        self._activity_lock = threading.Lock()
        self._active_cycles = 0
        self._init_db()

    @property
    def active(self) -> bool:
        with self._activity_lock:
            return self._active_cycles > 0

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0, factory=_ClosingConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS autodream_runs (
                    run_id TEXT PRIMARY KEY,
                    pruned_entries INTEGER NOT NULL DEFAULT 0,
                    graph_nodes_added INTEGER NOT NULL DEFAULT 0,
                    graph_edges_added INTEGER NOT NULL DEFAULT 0,
                    heartbeat_items INTEGER NOT NULL DEFAULT 0,
                    proposals_created INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS autodream_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    slug TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    content_md TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    evidence_count INTEGER NOT NULL DEFAULT 1,
                    dry_run_status TEXT NOT NULL DEFAULT 'verified_dry_run',
                    promotion_status TEXT NOT NULL DEFAULT 'unverified',
                    sandbox_verdict TEXT NOT NULL DEFAULT 'unverified',
                    sandbox_report_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    decided_at REAL NOT NULL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_autodream_proposals_status
                    ON autodream_proposals(status, created_at DESC);
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(autodream_proposals)").fetchall()}
            if "promotion_status" not in cols:
                conn.execute(
                    "ALTER TABLE autodream_proposals ADD COLUMN promotion_status TEXT NOT NULL DEFAULT 'unverified'"
                )
            if "sandbox_verdict" not in cols:
                conn.execute(
                    "ALTER TABLE autodream_proposals ADD COLUMN sandbox_verdict TEXT NOT NULL DEFAULT 'unverified'"
                )
            if "sandbox_report_json" not in cols:
                conn.execute(
                    "ALTER TABLE autodream_proposals ADD COLUMN sandbox_report_json TEXT NOT NULL DEFAULT '{}'"
                )

    def list_proposals(self, *, status: str | None = None, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM autodream_proposals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, max(1, min(int(limit), 100))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM autodream_proposals ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(int(limit), 100)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def recent_runs(self, *, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM autodream_runs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 50)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def status(self) -> dict[str, Any]:
        agenda = parse_heartbeat_agenda(self._heartbeat_path)
        pending = self.list_proposals(status="pending", limit=20)
        runs = self.recent_runs(limit=5)
        return {
            "heartbeat_path": str(self._heartbeat_path),
            "heartbeat_exists": self._heartbeat_path.is_file(),
            "heartbeat_open_items": [i for i in agenda if not i["done"]],
            "pending_proposals": pending,
            "recent_runs": runs,
        }

    def _seed_cognition_graph(
        self,
        *,
        checkpoints: Sequence[Mapping[str, Any]] = (),
        facts: Sequence[Mapping[str, Any]] = (),
    ) -> tuple[int, int]:
        if self._graph is None:
            return 0, 0
        nodes = 0
        edges = 0
        try:
            # 1. Seed active & paused persistent goals
            if self._learning is not None and hasattr(self._learning, "list_goals"):
                for g in self._learning.list_goals():
                    gid = f"goal:{g.goal_id}"
                    proj_id = f"project:{_slugify(g.domain or 'general')}"
                    self._graph.upsert_node(
                        node_id=proj_id,
                        kind="project",
                        label=(g.domain or "General").title(),
                        salience=0.75,
                    )
                    self._graph.upsert_node(
                        node_id=gid,
                        kind="goal",
                        label=g.title[:80],
                        salience=0.85 if g.status == "active" else 0.45,
                        attributes={"status": g.status, "priority": g.priority},
                    )
                    self._graph.link(src_id=gid, relation="belongs_to", dst_id=proj_id, weight=0.8, evidence="autodream_goal_sync")
                    nodes += 2
                    edges += 1

            # 2. Seed smart chat checkpoints (project workstreams!)
            for cp in checkpoints[:15]:
                proj = str(cp.get("project") or "").strip()
                title = str(cp.get("title") or "").strip()
                if not proj or not title:
                    continue
                proj_id = f"project:{_slugify(proj)}"
                cp_id = f"checkpoint:{cp.get('id') or _slugify(title)}"
                self._graph.upsert_node(node_id=proj_id, kind="project", label=proj[:60], salience=0.8)
                self._graph.upsert_node(
                    node_id=cp_id,
                    kind="concept",
                    label=title[:80],
                    salience=0.82 if cp.get("pinned") else 0.62,
                    attributes={"pinned": bool(cp.get("pinned")), "turns": int(cp.get("turns") or 1)},
                )
                self._graph.link(src_id=cp_id, relation="part_of", dst_id=proj_id, weight=0.75, evidence="smart_checkpoint")
                nodes += 2
                edges += 1

            # 3. Seed high-signal user facts
            for f in facts[:20]:
                k = str(f.get("key") or f.get("subject") or "").strip()
                v = str(f.get("value") or f.get("content") or "").strip()
                if not k or not v:
                    continue
                fid = f"fact:{_slugify(k)}"
                self._graph.upsert_node(
                    node_id=fid,
                    kind="preference",
                    label=f"{k}: {v[:60]}",
                    salience=0.7,
                )
                nodes += 1
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        return nodes, edges

    def _draft_friction_proposals(self, *, learning_loop: Any = None) -> int:
        """Scan repeated failure/correction learnings and draft dry-run-verified SKILL.md proposals."""
        if self._learning is None or not hasattr(self._learning, "generalized_entries"):
            return 0
        entries = list(self._learning.generalized_entries(scope="decision_log", limit=60))
        entries.extend(self._learning.generalized_entries(scope="user_profile", limit=40))
        if len(entries) < 2:
            return 0
        if learning_loop is not None:
            from .learning_loop_model import draft_friction_proposals_via_loop
            try:
                loop_created = draft_friction_proposals_via_loop(self, [e for e in entries if getattr(e, "scope", "") != "user_profile"], learning_loop)
            except Exception:
                loop_created = 0
                logger.debug("Learning loop failed while drafting friction proposals", exc_info=True)
            entries = [e for e in entries if getattr(e, "scope", "") == "user_profile"]
            if len(entries) < 2:
                return loop_created

        # Group friction entries by their strongest non-generic tag
        generic = {"reflexion", "failure", "correction", "owner_turn", "owner_correction", "failure_reflection", "decision_log", "user_profile"}
        tag_groups: dict[str, list[Any]] = {}
        tag_counts: Counter[str] = Counter()
        for e in entries:
            specific = [t for t in e.tags if t not in generic and len(t) >= 3]
            bucket = specific[0] if specific else ("owner-preferences" if e.scope == "user_profile" else "reliability")
            tag_groups.setdefault(bucket, []).append(e)
            tag_counts[bucket] += 1

        created = loop_created if learning_loop is not None else 0
        for bucket, count in tag_counts.most_common(3):
            if count < 2:
                continue
            slug = f"autodream-{_slugify(bucket)}"
            with self._lock, self._connect() as conn:
                exists = conn.execute(
                    "SELECT 1 FROM autodream_proposals WHERE slug = ?",
                    (slug,),
                ).fetchone()
            if exists:
                continue

            sample_lines = "\n".join(f"- {e.content[:180]}" for e in tag_groups[bucket][:4])
            title = f"AutoDream Skill Upgrade: {bucket.replace('_', ' ').replace('-', ' ').title()}"
            content_md = (
                "---\n"
                f"name: {slug}\n"
                f"description: Verified self-improvement playbook addressing {count} recurring {bucket} lessons\n"
                "tags:\n"
                "  - autodream\n"
                "  - reflexion\n"
                f"  - {_slugify(bucket)}\n"
                "---\n\n"
                f"# {title}\n\n"
                f"Proposed automatically by AutoDream after observing **{count}** recurring lessons in `{bucket}`.\n\n"
                "## Observed Friction Patterns\n"
                f"{sample_lines}\n\n"
                "## Standing Operating Rules\n"
                "1. Check prerequisites and existing conversation context before invoking external or looping tools.\n"
                "2. Apply the owner's stated preferences directly and concisely.\n"
                "3. Verify outcomes with concrete read-only evidence before reporting completion.\n"
            )
            ok, dry_status = validate_skill_proposal(content_md)
            if not ok:
                continue
            pid = f"prop_{uuid.uuid4().hex[:10]}"
            now = time.time()
            rationale = f"Synthesized from {count} recurring Reflexion lessons tagged '{bucket}'."
            with self._lock, self._connect() as conn:
                conn.execute(
                    """INSERT INTO autodream_proposals
                       (proposal_id, slug, kind, title, rationale, content_md, status, evidence_count, dry_run_status, created_at)
                       VALUES (?, ?, 'skill_upgrade', ?, ?, ?, 'pending', ?, ?, ?)""",
                    (pid, slug, title, rationale, content_md, count, dry_status, now),
                )
            if self._skill_probe_fn is not None:
                probe_res = self.verify_proposal_for_promotion(pid)
                if not probe_res["ok"]:
                    continue
            created += 1
            if self._board_card_creator is not None:
                try:
                    self._board_card_creator(
                        title=f"[AutoDream] Approve skill: {slug}",
                        column="todo",
                        priority=2,
                        tags=["autodream", "self-improvement", "needs-approval"],
                        notes=f"Proposal ID: {pid}\n{rationale}\nDry-run: {dry_status}\nApprove via POST /v1/cognition/autodream/proposals/{pid}/approve",
                    )
                except Exception:
                    logger.debug("Suppressed exception", exc_info=True)
        return created

    def _draft_workflow_proposals(self) -> int:
        """Crystallize repeated successful multi-tool workflow wins into reusable SKILL.md playbooks."""
        if self._learning is None or not hasattr(self._learning, "generalized_entries"):
            return 0
        entries = list(self._learning.generalized_entries(scope="learned_knowledge", limit=80))
        if len(entries) < 2:
            return 0
        generic = {"reflection", "owner_turn", "workflow_reflection", "learned_knowledge", "recovered", "auto"}
        tag_groups: dict[str, list[Any]] = {}
        tag_counts: Counter[str] = Counter()
        for e in entries:
            if "workflow_reflection" not in e.tags and "reflection" not in e.tags:
                continue
            specific = [t for t in e.tags if t not in generic and len(t) >= 3]
            if not specific:
                continue
            bucket = specific[0]
            tag_groups.setdefault(bucket, []).append(e)
            tag_counts[bucket] += 1

        created = 0
        for bucket, count in tag_counts.most_common(3):
            if count < 2:
                continue
            slug = f"autodream-workflow-{_slugify(bucket)}"
            with self._lock, self._connect() as conn:
                prior_rows = conn.execute(
                    """SELECT slug, evidence_count, status FROM autodream_proposals
                       WHERE slug = ? OR slug LIKE ?
                       ORDER BY evidence_count DESC, created_at DESC""",
                    (slug, f"{slug}-v%"),
                ).fetchall()
            # Iterative procedural skill refinement: once >= 2 additional verified runs
            # accumulate after a prior proposal, draft the next monotonic vN playbook.
            version = 1
            if prior_rows:
                prior_count = max(int(r["evidence_count"] or 0) for r in prior_rows)
                if count < prior_count + 2:
                    continue
                max_ver = 1
                for r in prior_rows:
                    rslug = str(r["slug"] or "")
                    m_ver = re.search(r"-v(\d+)$", rslug)
                    if m_ver:
                        max_ver = max(max_ver, int(m_ver.group(1)))
                version = max_ver + 1
            prop_slug = slug if version == 1 else f"{slug}-v{version}"
            with self._lock, self._connect() as conn:
                dup = conn.execute(
                    "SELECT 1 FROM autodream_proposals WHERE slug = ?",
                    (prop_slug,),
                ).fetchone()
            if dup is not None:
                continue

            # Extract concrete ordered tool sequences mentioned in workflow reflections when available.
            observed_tools: list[str] = []
            for e in tag_groups[bucket][:6]:
                for tok in re.findall(r"\b([a-z][a-z0-9]+_[a-z0-9_]+)\b", str(e.content or "")):
                    if tok not in observed_tools:
                        observed_tools.append(tok)
            seq_line = " -> ".join(observed_tools[:8]) if observed_tools else bucket
            sample_lines = "\n".join(f"- {e.content[:200]}" for e in tag_groups[bucket][:5])
            suffix = "" if version == 1 else f" (v{version} Refinement)"
            title = f"AutoDream Procedural Skill: {bucket.replace('_', ' ').replace('-', ' ').title()}{suffix}"
            content_md = (
                "---\n"
                f"name: {prop_slug}\n"
                f"description: Crystallized procedural playbook from {count} verified {bucket} runs\n"
                "tags:\n"
                "  - autodream\n"
                "  - procedural-skill\n"
                f"  - {_slugify(bucket)}\n"
                "---\n\n"
                f"# {title}\n\n"
                f"Crystallized automatically by AutoDream from **{count}** verified successful workflows using `{bucket}`.\n\n"
                "## Verified Tool Sequence\n"
                f"- Primary chain: `{seq_line}`\n\n"
                "## Verified Playbook Evidence\n"
                f"{sample_lines}\n\n"
                "## Reusable Procedure\n"
                "1. Inspect current workspace/device state before mutating.\n"
                f"2. Apply the verified `{seq_line}` sequence above (use background execution for long-running remote commands).\n"
                "3. Verify the concrete output on disk/device before reporting completion.\n"
            )
            ok, dry_status = validate_skill_proposal(content_md)
            if not ok:
                continue
            pid = f"prop_{uuid.uuid4().hex[:10]}"
            now = time.time()
            kind = "workflow_skill" if version == 1 else "workflow_skill_refinement"
            rationale = f"Crystallized from {count} verified multi-tool workflow runs using '{bucket}' (chain: {seq_line})."
            with self._lock, self._connect() as conn:
                conn.execute(
                    """INSERT INTO autodream_proposals
                       (proposal_id, slug, kind, title, rationale, content_md, status, evidence_count, dry_run_status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
                    (pid, prop_slug, kind, title, rationale, content_md, count, dry_status, now),
                )
            if self._skill_probe_fn is not None:
                probe_res = self.verify_proposal_for_promotion(pid)
                if not probe_res["ok"]:
                    continue
            created += 1
        return created

    def run_cycle(
        self,
        *,
        checkpoints: Sequence[Mapping[str, Any]] = (),
        facts: Sequence[Mapping[str, Any]] = (),
        synthesis_context: Mapping[str, Any] | None = None,
        learning_loop: Any = None,
    ) -> dict[str, Any]:
        """Run one safe, bounded AutoDream maintenance & self-improvement cycle."""
        with self._activity_lock:
            self._active_cycles += 1
        try:
            return self._run_cycle(checkpoints=checkpoints, facts=facts, synthesis_context=synthesis_context, learning_loop=learning_loop)
        finally:
            with self._activity_lock:
                self._active_cycles -= 1

    def _run_cycle(
        self,
        *,
        checkpoints: Sequence[Mapping[str, Any]],
        facts: Sequence[Mapping[str, Any]],
        synthesis_context: Mapping[str, Any] | None,
        learning_loop: Any = None,
    ) -> dict[str, Any]:
        pruned = 0
        if self._learning is not None and hasattr(self._learning, "consolidate"):
            try:
                pruned = int(self._learning.consolidate(max_age_days=30.0, min_importance=0.25))
            except Exception as exc:  # noqa: BLE001
                logger.debug("_run_cycle: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                pruned = 0

        nodes_added, edges_added = self._seed_cognition_graph(checkpoints=checkpoints, facts=facts)

        predictions_count = 0
        if self._graph is not None and hasattr(self._graph, "synthesize_predictions"):
            try:
                preds = self._graph.synthesize_predictions(context=dict(synthesis_context or {}))
                predictions_count = len(preds)
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)

        agenda = parse_heartbeat_agenda(self._heartbeat_path)
        open_agenda = [i for i in agenda if not i["done"]]
        if self._world is not None:
            try:
                self._world.observe(
                    domain="cognition",
                    key="heartbeat_agenda",
                    value={"path": str(self._heartbeat_path), "open_count": len(open_agenda), "items": open_agenda[:12]},
                    source="autodream",
                )
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)

        proposals_created = self._draft_friction_proposals(learning_loop=learning_loop) + self._draft_workflow_proposals()

        summary = (
            f"AutoDream: consolidated (pruned={pruned}), graph (+{nodes_added}n/+{edges_added}e, "
            f"preds={predictions_count}), heartbeat_items={len(open_agenda)}, new_proposals={proposals_created}"
        )
        rid = f"dream_{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO autodream_runs
                   (run_id, pruned_entries, graph_nodes_added, graph_edges_added,
                    heartbeat_items, proposals_created, summary, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (rid, pruned, nodes_added, edges_added, len(open_agenda), proposals_created, summary, now),
            )
        return {
            "ok": True,
            "run_id": rid,
            "pruned_entries": pruned,
            "graph_nodes_added": nodes_added,
            "graph_edges_added": edges_added,
            "predictions_count": predictions_count,
            "heartbeat_open_items": open_agenda,
            "proposals_created": proposals_created,
            "summary": summary,
        }

    def submit_skill_proposal(
        self,
        *,
        slug: str,
        title: str,
        content_md: str,
        rationale: str = "Synthesized skill draft",
        kind: str = "skill_upgrade",
        evidence_count: int = 1,
        scripts: Mapping[str, str] | None = None,
        verify: bool = True,
    ) -> dict[str, Any]:
        """Insert a synthesized skill proposal and optionally run the mandatory pre-promotion sandbox probe."""
        prop_slug = _slugify(slug)
        ok, dry_status = validate_skill_proposal(content_md)
        pid = f"prop_{uuid.uuid4().hex[:10]}"
        now = time.time()
        initial_status = "pending" if ok else "blocked"
        initial_promo = "unverified" if ok else "blocked_sandbox"
        initial_verdict = "unverified" if ok else "BLOCK"
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO autodream_proposals
                   (proposal_id, slug, kind, title, rationale, content_md, status,
                    evidence_count, dry_run_status, promotion_status, sandbox_verdict,
                    sandbox_report_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    pid,
                    prop_slug,
                    kind,
                    title,
                    rationale,
                    content_md,
                    initial_status,
                    max(1, int(evidence_count)),
                    dry_status,
                    initial_promo,
                    initial_verdict,
                    json.dumps({"dry_run_ok": ok, "reason": dry_status}),
                    now,
                ),
            )
        if not ok:
            return {
                "ok": False,
                "proposal_id": pid,
                "slug": prop_slug,
                "promotion_status": "blocked_sandbox",
                "sandbox_verdict": "BLOCK",
                "error": f"Dry-run validation failed: {dry_status}",
            }
        if verify:
            return self.verify_proposal_for_promotion(pid, scripts=scripts)
        return {
            "ok": True,
            "proposal_id": pid,
            "slug": prop_slug,
            "promotion_status": "unverified",
            "sandbox_verdict": "unverified",
        }

    def verify_proposal_for_promotion(
        self,
        proposal_id: str,
        *,
        scripts: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Mandatory fail-closed sandbox pre-promotion gate.

        No proposal can transition to `ready_for_promotion` unless both deterministic
        dry-run validation AND `skill_probe_fn(skill_dir)` succeed.
        """
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM autodream_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
        if row is None:
            return {"ok": False, "error": f"Proposal not found: {proposal_id}"}
        prop = dict(row)

        ok_dry, dry_reason = validate_skill_proposal(prop["content_md"])
        if not ok_dry:
            report = {"verdict": "BLOCK", "safe": False, "reason": dry_reason}
            self._record_probe_outcome(proposal_id, status="blocked", promotion_status="blocked_sandbox", verdict="BLOCK", report=report)
            return {
                "ok": False,
                "proposal_id": proposal_id,
                "slug": prop["slug"],
                "promotion_status": "blocked_sandbox",
                "sandbox_verdict": "BLOCK",
                "sandbox_report": report,
                "error": f"Dry-run validation failed: {dry_reason}",
            }

        safe, verdict, report, err = run_sandbox_probe_gate(
            proposal_id=proposal_id,
            slug=prop["slug"],
            content_md=prop["content_md"],
            skill_probe_fn=self._skill_probe_fn,
            scripts=scripts,
        )
        if not safe:
            self._record_probe_outcome(
                proposal_id, status="blocked", promotion_status="blocked_sandbox", verdict=verdict, report=report
            )
            return {
                "ok": False,
                "proposal_id": proposal_id,
                "slug": prop["slug"],
                "promotion_status": "blocked_sandbox",
                "sandbox_verdict": verdict,
                "sandbox_report": report,
                "error": err,
            }

        if not has_passing_independent_verification(prop):
            return {"ok": False, "proposal_id": proposal_id, "slug": prop["slug"], "promotion_status": "blocked_sandbox", "sandbox_verdict": "MISSING_VERIFY", "error": "Learning-loop proposal lacks a passing independent verification receipt."}
        self._record_probe_outcome(
            proposal_id, status="pending", promotion_status="ready_for_promotion", verdict=verdict, report=report
        )
        return {
            "ok": True,
            "proposal_id": proposal_id,
            "slug": prop["slug"],
            "promotion_status": "ready_for_promotion",
            "sandbox_verdict": verdict,
            "sandbox_report": report,
        }

    def _record_probe_outcome(
        self,
        proposal_id: str,
        *,
        status: str,
        promotion_status: str,
        verdict: str,
        report: Mapping[str, Any],
    ) -> None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT kind, sandbox_report_json FROM autodream_proposals WHERE proposal_id = ?", (proposal_id,)
            ).fetchone()
            stored = merge_preserved_independent_verification(
                row["kind"] if row is not None else "", row["sandbox_report_json"] if row is not None else "", report
            )
            conn.execute(
                """UPDATE autodream_proposals
                   SET status = ?, promotion_status = ?, sandbox_verdict = ?, sandbox_report_json = ?
                   WHERE proposal_id = ?""",
                (status, promotion_status, verdict, json.dumps(stored, default=str), proposal_id),
            )

    def approve_proposal(
        self,
        proposal_id: str,
        *,
        require_sandbox_probe: bool | None = None,
    ) -> dict[str, Any]:
        """Owner-approved activation of a verified AutoDream skill proposal (fail-closed)."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM autodream_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
            if row is None:
                return {"ok": False, "error": f"Proposal not found: {proposal_id}"}
            prop = dict(row)

        if prop.get("promotion_status") == "blocked_sandbox" or prop.get("status") == "blocked":
            return {
                "ok": False,
                "proposal_id": proposal_id,
                "promotion_status": "blocked_sandbox",
                "error": "Proposal is blocked by sandbox verification and cannot be approved.",
            }

        if not has_passing_independent_verification(prop):
            return {"ok": False, "proposal_id": proposal_id, "promotion_status": "blocked_sandbox", "error": "Learning-loop proposal lacks a passing independent verification receipt."}
        ok, reason = validate_skill_proposal(prop["content_md"])
        if not ok:
            return {"ok": False, "error": f"Dry-run validation failed: {reason}"}

        enforce_probe = self._skill_probe_fn is not None if require_sandbox_probe is None else bool(require_sandbox_probe)
        if enforce_probe and prop.get("promotion_status") != "ready_for_promotion":
            probe_res = self.verify_proposal_for_promotion(proposal_id)
            if not probe_res["ok"]:
                return probe_res

        saved_path = ""
        if self._skill_saver is not None:
            try:
                res = self._skill_saver(prop["slug"], prop["content_md"])
            except PermissionError as exc:
                return {"ok": False, "error": str(exc)}
            saved_path = str(res) if res else prop["slug"]
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE autodream_proposals SET status = 'approved', promotion_status = 'approved', decided_at = ? WHERE proposal_id = ?", (now, proposal_id))
        return {"ok": True, "proposal_id": proposal_id, "slug": prop["slug"], "status": "approved", "saved": saved_path}

    def reject_proposal(self, proposal_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE autodream_proposals SET status = 'rejected', decided_at = ? WHERE proposal_id = ?", (time.time(), proposal_id))
            if cur.rowcount == 0:
                return {"ok": False, "error": f"Proposal not found: {proposal_id}"}
        return {"ok": True, "proposal_id": proposal_id, "status": "rejected"}
