"""Optional working methods, independent of agent identities and authorization."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

_METHODS = {
    "research": (
        "Research Specialist",
        "Compare primary sources where available. Cite the evidence for each key claim, distinguish inference from fact and flag unresolved questions.",
    ),
    "planning": (
        "Planning Specialist",
        "Start with the desired outcome and constraints. Sequence the work, identify dependencies and give a practical first step.",
    ),
    "writing": (
        "Writing Specialist",
        "Write for the intended reader and purpose. Preserve the author’s meaning and voice, check factual claims and return a polished draft.",
    ),
    "creative": (
        "Creative Specialist",
        "Explore contrasting directions within the brief. Explain trade-offs and develop the strongest option into a usable concept.",
    ),
    "technical": (
        "Technical Specialist",
        "Reproduce the issue or establish a baseline. Prefer a small reversible change. Report verification, limitations and rollback steps.",
    ),
    "review": (
        "Review Specialist",
        "Check the work against its requirements. Rank findings by impact, cite evidence and distinguish confirmed defects from open risks.",
    ),
}


def profiles(state: Path, change: dict[str, Any] | None = None) -> dict[str, Any]:
    rows = [
        {"id": k, "name": n, "instructions": i, "version": 1, "template": True}
        for k, (n, i) in _METHODS.items()
    ]
    path = state / "work_profiles.sqlite3"
    if not path.exists() and change is None:
        return {"ok": True, "profiles": rows}
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE IF NOT EXISTS profiles (id TEXT PRIMARY KEY, name TEXT, instructions TEXT, version INTEGER)"
        )
        if change is not None:
            action = change.get("action")
            key, version = change.get("id"), change.get("version")
            if action not in ("create", "edit", "delete") or set(change) - {
                "action",
                "id",
                "name",
                "instructions",
                "version",
            }:
                raise ValueError("Unsupported profile operation or field.")
            if action != "create" and (
                not isinstance(key, str)
                or type(version) is not int
                or not 0 < version < 2**63
            ):
                raise ValueError("Select a saved profile and version.")
            if action != "delete":
                name, method = change.get("name"), change.get("instructions")
                if (
                    not isinstance(name, str)
                    or not 0 < len(name.strip()) <= 64
                    or not name.isprintable()
                ):
                    raise ValueError("Enter a title of up to 64 characters.")
                if not isinstance(method, str) or not 0 < len(method.strip()) <= 3000:
                    raise ValueError(
                        "Enter working instructions of up to 3000 characters."
                    )
                name, method = name.strip(), method.strip()
            if action == "create":
                key = "custom_" + uuid.uuid4().hex
                result = db.execute(
                    "INSERT INTO profiles VALUES (?, ?, ?, 1)", (key, name, method)
                )
            elif action == "edit":
                result = db.execute(
                    "UPDATE profiles SET name=?, instructions=?, version=version+1 WHERE id=? AND version=?",
                    (name, method, key, version),
                )
            else:
                result = db.execute(
                    "DELETE FROM profiles WHERE id=? AND version=?", (key, version)
                )
            if not result.rowcount:
                raise ValueError(
                    "Profile changed or unavailable. Reload before trying again."
                )
        rows.extend(
            dict(r, template=False)
            for r in db.execute("SELECT * FROM profiles ORDER BY name COLLATE NOCASE")
        )
    return {
        "ok": True,
        "profiles": rows,
        **({"changed": key} if change is not None else {}),
    }


def resolve_profile(state: Path, key: str) -> dict[str, Any]:
    for row in profiles(state)["profiles"]:
        if row["id"] == key:
            return row
    raise ValueError(
        "Unknown working profile. Check the ID in Agents → Agent Profiles."
    )
