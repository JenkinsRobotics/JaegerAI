"""On-demand journal projections. Only source links and fixed owner ratings persist."""

from __future__ import annotations

import json
import re
import time
from sqlite3 import Connection, Row
from typing import Any

# Apply at both capture and read time, including pre-existing journal links.
OWNER_CHAT = """
    r.journal_eligible=1 AND lower(trim(s.session_id)) NOT GLOB 'sess_guest_*' AND coalesce(json_extract(s.metadata_json,'$.restricted'),0)=0
    AND coalesce(json_extract(s.metadata_json,'$.internal'),0)=0
    AND coalesce(json_extract(s.metadata_json,'$.kind'),'') IN ('','chat','owner')
    AND (coalesce(json_extract(s.metadata_json,'$.actor'),'owner') = 'owner'
         OR json_extract(s.metadata_json,'$.actor') LIKE 'owner:%')
    AND coalesce(json_extract(r.result_json,'$.agent_id'),'') IN ('','default')
    AND coalesce(json_extract(r.result_json,'$.character_id'),'') IN ('','default')
    AND coalesce(json_extract(s.metadata_json,'$.bot_id'),'') IN ('','default')
    AND coalesce(json_extract(s.metadata_json,'$.agent_id'),'') IN ('','default')
    AND coalesce(json_extract(s.metadata_json,'$.character_id'),'') IN ('','default')
"""
RATINGS = (None, "confirmed", "needs review", "incorrect")
PAGE_SIZE = 30


def capture(conn: Connection, agent: str, request_id: str) -> None:
    linked = conn.execute(
        f"""INSERT OR IGNORE INTO awake_work(agent, request_id, recorded_at)
            SELECT a.agent, r.request_id, r.updated_at FROM awake_state a
            JOIN requests r ON r.request_id=:rid JOIN sessions s ON r.session_id=s.session_id
            WHERE a.agent=:agent AND a.state='awake'
            AND json_extract(a.settings,'$.journal_work')=1 AND {OWNER_CHAT}""",
        {"rid": request_id, "agent": agent},
    )

    # A later import must not turn a known request ID into retrospective consent.
    if not linked.rowcount:
        conn.execute(
            "UPDATE requests SET journal_eligible=0 WHERE request_id=?", (request_id,)
        )


def _evidence(check: Any) -> tuple[bool, int, int, int]:
    """Recognize the historical TaskEvidence receipt, never reopen a project file."""
    if not isinstance(check, dict):
        return False, 0, 0, 0
    runs, files = check.get("runs"), check.get("artifacts")
    if not isinstance(runs, list) or not isinstance(files, list):
        return False, 0, 0, 0
    if not all(
        isinstance(r, dict)
        and type(r.get("exit_code")) is int
        and isinstance(r.get("command"), str)
        and r["command"]
        for r in runs
    ):
        return False, 0, 0, 0
    valid_files = all(
        isinstance(f, dict)
        and isinstance(f.get("path"), str)
        and f["path"]
        and type(f.get("size_bytes")) is int
        and f["size_bytes"] > 0
        and re.fullmatch("[a-f0-9]{64}", str(f.get("sha256", "")))
        for f in files
    )
    verified = (
        bool(runs or files)
        and valid_files
        and check.get("issues") == []
        and (not runs or runs[-1]["exit_code"] == 0)
    )
    return (
        verified,
        len(runs),
        sum(r["exit_code"] != 0 for r in runs),
        len(files) if valid_files else 0,
    )


def _entry(row: Row) -> dict[str, Any]:
    status = row["status"]
    complete = status == "completed" and bool(row["reported_complete"])
    check = json.loads(row["receipt"]) if row["receipt"] else None
    verified, runs, errors, files = _evidence(check)
    if status in ("interrupted", "cancelled") or row["stopped"]:
        outcome = "stopped"
    elif status == "failed":
        outcome = "failed"
    elif not complete or (row["has_check"] and not verified):
        outcome = "incomplete"
    else:
        outcome = "verified" if verified else "reported"

    reflection = proposal = ""
    if errors and outcome == "verified":
        reflection = "An earlier check failed. The final check passed."
        proposal = "Repeat the same check after edits to catch regressions."
    elif outcome in ("failed", "incomplete"):
        reflection = "The run ended without establishing completion."
        proposal = "Review the source and agree on a check before retrying."
    elif outcome == "reported":
        reflection = "Completion was reported without an output check."

    observed = [
        f"{label}: {count}"
        for label, count in (
            ("Tool calls", row["calls"]),
            ("Checks", runs),
            ("Failed checks", errors),
            ("File receipts", files),
        )
        if count
    ]
    link = {
        k: row[k]
        for k in ("request_id", "session_id", "recorded_at", "updated_at", "assessment")
    }
    if row["pinned"]:
        link["pinned"] = True
    return {
        **link,
        "link": link,
        "status": status,
        "reported_complete": int(complete),
        "outcome": outcome,
        "reflection": reflection,
        "proposal": proposal,
        "observation": " · ".join(observed) or "No tool or output checks recorded.",
    }


def journal_rows(conn: Connection, agent: str, since: float, until: float, *, soul=False):
    return conn.execute(
        f"""SELECT w.recorded_at, w.request_id, w.assessment, w.pinned, w.reviewed_at, r.session_id, r.status, r.updated_at,
            result_json_is_complete(r.result_json) AS reported_complete,
            json_extract(r.result_json,'$.verdict') IN ('interrupted','cancelled') AS stopped,
            coalesce(json_array_length(r.result_json,'$.tool_calls'),0) AS calls,
            json_type(r.result_json,'$.verification') IS NOT NULL AS has_check,
            CASE WHEN json_type(r.result_json,'$.verification')='object'
              THEN json_extract(r.result_json,'$.verification') END AS receipt
            FROM awake_work w JOIN requests r ON w.request_id=r.request_id
            JOIN sessions s ON r.session_id=s.session_id
            WHERE w.agent=:agent AND {OWNER_CHAT} AND (w.recorded_at>=:since OR (:soul AND w.pinned=1))
            AND (NOT :soul OR json_type(r.result_json,'$.verification')='object') AND w.recorded_at<:until
            ORDER BY w.recorded_at DESC, w.request_id DESC""",
        {"agent": agent, "since": since, "until": until, "soul": soul},
    )


def page(
    conn: Connection, agent: str, *, q="", since=0, until=1e12, offset=0
) -> dict[str, Any]:
    if not isinstance(q, str) or len(q) > 120 or type(offset) is not int or offset < 0:
        raise ValueError("Invalid search or page")
    if (
        not all(type(t) in (int, float) and 0 <= t <= 1e12 for t in (since, until))
        or until <= since
    ):
        raise ValueError("Invalid date range")
    terms = q.casefold().split()
    rows = journal_rows(conn, agent, since, until)
    entries = []
    for row in rows:
        entry = _entry(row)
        if terms:
            text = " ".join(
                entry[k] or ""
                for k in (
                    "outcome",
                    "observation",
                    "reflection",
                    "proposal",
                    "assessment",
                    "request_id",
                )
            ).casefold()
            if not all(term in text for term in terms):
                continue
        if offset:
            offset -= 1
        elif len(entries) == PAGE_SIZE:
            return {"entries": entries, "has_more": True}
        else:
            entries.append(entry)
    return {"entries": entries, "has_more": False}


def change(conn: Connection, agent: str, body: dict) -> bool:
    action, link = body.get("action"), body.get("link")
    keys = {"request_id", "session_id", "recorded_at", "updated_at", "assessment"}
    if (
        action not in ("remove", "restore", "assess", "pin", "unpin")
        or not isinstance(link, dict)
        or set(link) - {"pinned"} != keys
        or ("pinned" in link and link["pinned"] is not True)
        or (action == "pin" and "pinned" in link)
        or (action == "unpin" and "pinned" not in link)
        or set(body)
        != (
            {"action", "link", "assessment"}
            if action == "assess"
            else {"action", "link"}
        )
        or link["assessment"] not in RATINGS
        or body.get("assessment") not in RATINGS
        or not all(
            isinstance(link[k], str) and link[k] for k in ("session_id", "request_id")
        )
        or not all(
            type(link[k]) in (int, float) and 0 < link[k] < 1e12
            for k in ("recorded_at", "updated_at")
        )
    ):
        raise ValueError("Invalid journal link or owner review")
    params = {
        **link,
        "agent": agent,
        "next": body.get("assessment"),
        "pinned": int(link.get("pinned", False)),
        "review": time.time(),
    }
    conn.execute("BEGIN IMMEDIATE")
    source = conn.execute(
        f"""SELECT r.request_id FROM requests r JOIN sessions s ON r.session_id=s.session_id
            WHERE r.session_id=:session_id AND r.request_id=:request_id AND {OWNER_CHAT}
            AND r.created_at<=:recorded_at AND :recorded_at<=r.updated_at AND r.updated_at=:updated_at
            AND r.status IN ('completed','failed','cancelled','interrupted')""",
        params,
    ).fetchone()
    if not source:
        return False
    if action == "restore":
        return bool(
            conn.execute(
                """INSERT OR IGNORE INTO awake_work(agent, request_id, recorded_at, assessment, pinned, reviewed_at)
               SELECT agent, :request_id, :recorded_at, :assessment, :pinned, :review FROM awake_state
               WHERE agent=:agent AND json_extract(settings,'$.journal_work')=1""",
                params,
            ).rowcount
        )
    where = """ WHERE agent=:agent AND request_id=:request_id AND recorded_at=:recorded_at
               AND assessment IS :assessment AND pinned=:pinned"""
    sql = {
        "remove": "DELETE FROM awake_work",
        "assess": "UPDATE awake_work SET assessment=:next, reviewed_at=:review",
        "pin": "UPDATE awake_work SET pinned=1, reviewed_at=:review",
        "unpin": "UPDATE awake_work SET pinned=0, reviewed_at=:review",
    }
    return bool(conn.execute(sql[action] + where, params).rowcount)
