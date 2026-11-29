"""Owner-curated work annotations, coaching preferences, and recorded focus."""
from __future__ import annotations

import json
import math
import time
import uuid
from datetime import date
from typing import Any

NEEDS = ("essentials", "stability", "connection", "mastery", "growth")
AREAS = ("Health & Rest", "Home & Daily Life", "Money & Admin", "Relationships & Community",
         "Work", "Learning & Creativity", "Meaning & Recreation")
KINDS = {"capture", "reminder", "goal", "task", "plan"}
STATES = {"inbox", "next", "waiting", "reference", "archived", "done"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS work_review_items(
    kind TEXT NOT NULL, source_id TEXT NOT NULL, title TEXT NOT NULL,
    state TEXT NOT NULL, area TEXT NOT NULL, need TEXT NOT NULL,
    next_action TEXT NOT NULL, due TEXT NOT NULL, risk TEXT NOT NULL, project TEXT NOT NULL,
    reviewed_at REAL, PRIMARY KEY(kind, source_id)
);
CREATE TABLE IF NOT EXISTS work_focus_entries(
    entry_id TEXT PRIMARY KEY, kind TEXT NOT NULL, source_id TEXT NOT NULL,
    area TEXT NOT NULL, need TEXT NOT NULL, minutes INTEGER NOT NULL, recorded_at REAL NOT NULL,
    FOREIGN KEY(kind, source_id) REFERENCES work_review_items(kind, source_id)
);
CREATE INDEX IF NOT EXISTS work_focus_recorded ON work_focus_entries(recorded_at);
CREATE TABLE IF NOT EXISTS work_coaching(
    id INTEGER PRIMARY KEY CHECK(id=1), style TEXT NOT NULL, instructions TEXT NOT NULL,
    areas_json TEXT NOT NULL, reviewed_at REAL
);
"""


def _text(body: dict, name: str, size: int, *, required: bool = False) -> str:
    value = body.get(name, "")
    if not isinstance(value, str) or len(value.strip()) > size or (required and not value.strip()):
        raise ValueError(f"Invalid {name.replace('_', ' ')} (maximum {size} characters).")
    return value.strip()


def snapshot(store: Any) -> dict:
    with store._lock, store._connect() as conn:
        items = conn.execute("SELECT * FROM work_review_items ORDER BY reviewed_at DESC, rowid DESC").fetchall()
        focus = conn.execute(
            "SELECT area,need,minutes,recorded_at FROM work_focus_entries WHERE recorded_at >= ? ORDER BY recorded_at DESC",
            (time.time() - 90 * 86400,),
        ).fetchall()
        row = conn.execute("SELECT * FROM work_coaching WHERE id=1").fetchone()
    coaching = ({"style": row["style"], "instructions": row["instructions"],
                 "areas": json.loads(row["areas_json"]), "reviewed_at": row["reviewed_at"]}
                if row else {"style": "adaptive", "instructions": "", "areas": list(AREAS), "reviewed_at": None})
    return {"items": [dict(item) for item in items], "focus": [dict(entry) for entry in focus], "coaching": coaching}


def change(store: Any, body: dict) -> dict:
    action = body.get("action")
    now = time.time()
    with store._lock, store._connect() as conn:
        if action == "coaching":
            style = _text(body, "style", 12, required=True)
            instructions = _text(body, "instructions", 500)
            areas = body.get("areas", AREAS)
            if style not in {"adaptive", "guided", "brief"} or not isinstance(areas, (list, tuple)) or not 1 <= len(areas) <= 14:
                raise ValueError("Choose a coaching style and between 1 and 14 life areas.")
            if any(not isinstance(area, str) or not 1 <= len(area.strip()) <= 40 for area in areas):
                raise ValueError("Life area names must have between 1 and 40 characters.")
            areas = list(dict.fromkeys(area.strip() for area in areas))
            conn.execute(
                """INSERT INTO work_coaching VALUES (1,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET style=excluded.style, instructions=excluded.instructions,
                   areas_json=excluded.areas_json, reviewed_at=COALESCE(excluded.reviewed_at,work_coaching.reviewed_at)""",
                (style, instructions, json.dumps(areas), now if body.get("reviewed") is True else None),
            )
        elif action in ("capture", "review", "focus"):
            kind = "capture" if action == "capture" else _text(body, "kind", 20, required=True)
            if kind not in KINDS:
                raise ValueError("Unknown work source.")
            source_id = _text(body, "source_id", 512, required=action != "capture") or uuid.uuid4().hex
            if action == "capture":
                title = _text(body, "title", 400, required=True)
                conn.execute(
                    "INSERT OR IGNORE INTO work_review_items VALUES (?,?,?,'inbox','','','','','','',NULL)",
                    (kind, source_id, title),
                )
            elif action == "review":
                title = _text(body, "title", 400, required=True)
                state = _text(body, "state", 20, required=True)
                area, need = _text(body, "area", 40), _text(body, "need", 20)
                next_action = _text(body, "next_action", 400)
                due, risk = _text(body, "due", 10), _text(body, "risk", 400)
                project = _text(body, "project", 520)
                if project and not project.startswith(("goal:", "plan:")):
                    raise ValueError("Choose a saved goal or plan.")
                if state not in STATES or (need and need not in NEEDS):
                    raise ValueError("Choose a valid work state and need.")
                if state == "next" and not next_action:
                    raise ValueError("Write a next action before marking this as Next.")
                if due and date.fromisoformat(due).isoformat() != due:
                    raise ValueError("Enter a calendar date.")
                conn.execute(
                    """INSERT INTO work_review_items VALUES (?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(kind,source_id) DO UPDATE SET title=excluded.title,state=excluded.state,
                       area=excluded.area,need=excluded.need,next_action=excluded.next_action,due=excluded.due,
                       risk=excluded.risk,project=excluded.project,reviewed_at=excluded.reviewed_at""",
                    (kind, source_id, title, state, area, need, next_action, due, risk, project, now),
                )
            else:
                entry_id = _text(body, "entry_id", 80, required=True)
                minutes = body.get("minutes")
                if type(minutes) is not int or not 1 <= minutes <= 1440:
                    raise ValueError("Enter between 1 and 1440 minutes.")
                recorded_at = body.get("recorded_at", now)
                if type(recorded_at) not in (int, float) or not math.isfinite(recorded_at) or not now - 90 * 86400 <= recorded_at <= now + 10:
                    raise ValueError("Choose a focus date within the last 90 days.")
                item = conn.execute(
                    "SELECT area,need FROM work_review_items WHERE kind=? AND source_id=?", (kind, source_id),
                ).fetchone()
                if item is None or not item["area"] or not item["need"]:
                    raise ValueError("Choose a life area and a need before logging focus.")
                conn.execute("INSERT OR IGNORE INTO work_focus_entries VALUES (?,?,?,?,?,?,?)",
                             (entry_id, kind, source_id, item["area"], item["need"], minutes, min(recorded_at, now)))
        else:
            raise ValueError("Unknown Work review action.")
    return snapshot(store)
