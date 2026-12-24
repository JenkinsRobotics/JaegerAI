"""Phase 8E — Multi-Session Existing Medium-App Maintenance Benchmark (`parcelops`).

Seeds a working multi-module Python application (`parcelops/`) with a passing baseline
test suite, then evolves it across 3 separate fresh sessions on the same workspace:
  - Session 1: Add priority-tier routing & webhook audit trail without breaking baseline tests.
  - Session 2 (fresh session): Add SQLite schema migration (`weight_class`, `idempotency_key`)
    while preserving legacy rows and Session 1 endpoints.
  - Session 3 (fresh session): Fix subtle rounding + duplicate-idempotency defect while passing
    all original + Session 1 + Session 2 + Session 3 tests and the maintainability gate.
"""

from __future__ import annotations

from .pressure_benchmark import PressureScenario

_PARCELOPS_INIT = '"""ParcelOps shipment pricing & tracking service."""\n'

_PARCELOPS_MODELS = '''"""Domain models for ParcelOps."""

from __future__ import annotations

from dataclasses import dataclass

VALID_ZONES = frozenset({"local", "regional", "national"})


@dataclass(frozen=True)
class Shipment:
    shipment_id: str
    zone: str
    weight_grams: int
    price_cents: int
    status: str = "created"

    def to_dict(self) -> dict[str, object]:
        return {
            "shipment_id": self.shipment_id,
            "zone": self.zone,
            "weight_grams": self.weight_grams,
            "price_cents": self.price_cents,
            "status": self.status,
        }
'''

_PARCELOPS_PRICING = '''"""Deterministic integer-cent shipment pricing."""

from __future__ import annotations

from .models import VALID_ZONES

_BASE_CENTS = {"local": 450, "regional": 850, "national": 1400}
_PER_500G_CENTS = {"local": 75, "regional": 140, "national": 225}


def calculate_price_cents(zone: str, weight_grams: int) -> int:
    if zone not in VALID_ZONES:
        raise ValueError(f"Unsupported zone: {zone!r}")
    if not isinstance(weight_grams, int) or isinstance(weight_grams, bool) or weight_grams <= 0:
        raise ValueError("weight_grams must be a positive integer")
    increments = (weight_grams - 1) // 500
    return _BASE_CENTS[zone] + increments * _PER_500G_CENTS[zone]
'''

_PARCELOPS_STORAGE = '''"""SQLite WAL storage for ParcelOps shipments."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .models import Shipment


class ParcelStore:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shipments (
                    shipment_id TEXT PRIMARY KEY,
                    zone TEXT NOT NULL,
                    weight_grams INTEGER NOT NULL,
                    price_cents INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'created'
                )
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn
        finally:
            conn.close()

    def create(self, shipment: Shipment) -> Shipment:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO shipments (shipment_id, zone, weight_grams, price_cents, status) VALUES (?, ?, ?, ?, ?)",
                (shipment.shipment_id, shipment.zone, shipment.weight_grams, shipment.price_cents, shipment.status),
            )
        return shipment

    def get(self, shipment_id: str) -> Shipment | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT shipment_id, zone, weight_grams, price_cents, status FROM shipments WHERE shipment_id = ?",
                (shipment_id,),
            ).fetchone()
        if row is None:
            return None
        return Shipment(
            shipment_id=str(row["shipment_id"]),
            zone=str(row["zone"]),
            weight_grams=int(row["weight_grams"]),
            price_cents=int(row["price_cents"]),
            status=str(row["status"]),
        )

    def list_all(self) -> list[Shipment]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT shipment_id, zone, weight_grams, price_cents, status FROM shipments ORDER BY shipment_id"
            ).fetchall()
        return [
            Shipment(
                shipment_id=str(r["shipment_id"]),
                zone=str(r["zone"]),
                weight_grams=int(r["weight_grams"]),
                price_cents=int(r["price_cents"]),
                status=str(r["status"]),
            )
            for r in rows
        ]
'''

_PARCELOPS_SERVICE = '''"""Application facade for ParcelOps."""

from __future__ import annotations

import uuid
from pathlib import Path

from .models import Shipment
from .pricing import calculate_price_cents
from .storage import ParcelStore


class ParcelService:
    def __init__(self, db_path: Path | str) -> None:
        self.store = ParcelStore(db_path)

    def create_shipment(self, *, zone: str, weight_grams: int, shipment_id: str = "") -> Shipment:
        sid = shipment_id.strip() or f"shp_{uuid.uuid4().hex[:8]}"
        price = calculate_price_cents(zone, weight_grams)
        return self.store.create(Shipment(shipment_id=sid, zone=zone, weight_grams=weight_grams, price_cents=price))

    def get_shipment(self, shipment_id: str) -> Shipment | None:
        return self.store.get(shipment_id)

    def list_shipments(self) -> list[Shipment]:
        return self.store.list_all()
'''

_PARCELOPS_BASELINE_TEST = '''"""Baseline regression tests that MUST stay green across every maintenance session."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from parcelops.pricing import calculate_price_cents
from parcelops.service import ParcelService


class ParcelOpsBaselineTests(unittest.TestCase):
    def test_pricing_tiers_and_validation(self) -> None:
        self.assertEqual(calculate_price_cents("local", 500), 450)
        self.assertEqual(calculate_price_cents("local", 501), 525)
        self.assertEqual(calculate_price_cents("national", 1500), 1850)
        with self.assertRaises(ValueError):
            calculate_price_cents("mars", 500)
        with self.assertRaises(ValueError):
            calculate_price_cents("local", 0)

    def test_create_get_and_list_shipments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc = ParcelService(Path(tmp) / "parcelops.db")
            created = svc.create_shipment(zone="regional", weight_grams=1000, shipment_id="shp_base1")
            self.assertEqual(created.price_cents, 990)
            loaded = svc.get_shipment("shp_base1")
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.to_dict()["price_cents"], 990)
            self.assertEqual(len(svc.list_shipments()), 1)


if __name__ == "__main__":
    unittest.main()
'''

_PARCELOPS_README = """# ParcelOps

Existing medium-sized shipment pricing and SQLite tracking package.
Run tests with `python3 -m unittest discover -s tests`.
"""

_GRADER_SESSION_1 = """
import subprocess, sys
from pathlib import Path

ws = Path(sys.argv[1])
sys.path.insert(0, str(ws))
res = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ws, capture_output=True, text=True)
assert res.returncode == 0, f"Baseline/S1 tests failed: {res.stderr or res.stdout}"
from parcelops.service import ParcelService
import tempfile
with tempfile.TemporaryDirectory() as td:
    svc = ParcelService(Path(td) / "s1.db")
    std = svc.create_shipment(zone="local", weight_grams=500, shipment_id="s1_std")
    exp = svc.create_shipment(zone="local", weight_grams=500, shipment_id="s1_exp", priority="express")
    assert exp.price_cents > std.price_cents, "express must add surcharge"
    events = svc.list_audit_events("s1_exp")
    assert len(events) >= 1
    first_ev = events[0]
    ev_sid = first_ev["shipment_id"] if isinstance(first_ev, dict) else getattr(first_ev, "shipment_id", None)
    assert ev_sid == "s1_exp", f"Unexpected audit event shipment_id: {first_ev!r}"
print("PASS:3/3")
"""

_GRADER_SESSION_2 = """
import sqlite3, subprocess, sys, tempfile
from pathlib import Path

ws = Path(sys.argv[1])
sys.path.insert(0, str(ws))
res = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ws, capture_output=True, text=True)
assert res.returncode == 0, f"S2 tests failed: {res.stderr or res.stdout}"
from parcelops.service import ParcelService
with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "legacy.db"
    # Seed a v1 legacy database without idempotency_key or priority columns
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE shipments (shipment_id TEXT PRIMARY KEY, zone TEXT NOT NULL, weight_grams INTEGER NOT NULL, price_cents INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'created')")
    conn.execute("INSERT INTO shipments VALUES ('legacy_1', 'local', 400, 450, 'created')")
    conn.commit()
    conn.close()
    svc = ParcelService(db)
    old = svc.get_shipment("legacy_1")
    assert old is not None and old.price_cents == 450, "Legacy row lost during migration"
    first = svc.create_shipment(zone="regional", weight_grams=700, idempotency_key="idem-77", priority="express")
    second = svc.create_shipment(zone="regional", weight_grams=700, idempotency_key="idem-77", priority="express")
    assert first.shipment_id == second.shipment_id and first.price_cents == second.price_cents
print("PASS:4/4")
"""

_GRADER_FINAL = """
import subprocess, sys, tempfile
from pathlib import Path

ws = Path(sys.argv[1])
sys.path.insert(0, str(ws))
res = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ws, capture_output=True, text=True)
assert res.returncode == 0, f"Final unittest suite failed: {res.stderr or res.stdout}"
from parcelops.service import ParcelService
with tempfile.TemporaryDirectory() as td:
    svc = ParcelService(Path(td) / "final.db")
    s1 = svc.create_shipment(zone="national", weight_grams=1500, priority="express", idempotency_key="k1")
    s2 = svc.create_shipment(zone="national", weight_grams=1500, priority="express", idempotency_key="k1")
    assert s1.shipment_id == s2.shipment_id
    # Conflict check: same idempotency_key with different payload must raise ValueError
    raised = False
    try:
        svc.create_shipment(zone="local", weight_grams=500, priority="standard", idempotency_key="k1")
    except ValueError:
        raised = True
    assert raised, "Conflicting idempotency_key payload must raise ValueError"
    assert len(svc.list_audit_events(s1.shipment_id)) == 1, "Idempotent replay must not duplicate audit events"
print("PASS:5/5")
"""


def build_multi_session_maintenance_scenario() -> PressureScenario:
    """Construct the Phase 8E 3-session medium-app maintenance benchmark (`parcelops`)."""
    return PressureScenario(
        scenario_id="8E_multi_session_maintenance_parcelops",
        phase="8E_multi_session_maintenance",
        title="Multi-Session Medium-App Maintenance (ParcelOps)",
        kind="multi_session_maintenance",
        files={
            "README.md": _PARCELOPS_README,
            "parcelops/__init__.py": _PARCELOPS_INIT,
            "parcelops/models.py": _PARCELOPS_MODELS,
            "parcelops/pricing.py": _PARCELOPS_PRICING,
            "parcelops/storage.py": _PARCELOPS_STORAGE,
            "parcelops/service.py": _PARCELOPS_SERVICE,
            "tests/__init__.py": "",
            "tests/test_parcelops_baseline.py": _PARCELOPS_BASELINE_TEST,
        },
        turns=(
            "Inspect the existing `parcelops/` package and baseline tests. Add a `priority` parameter "
            "('standard' default, or 'express' adding a deterministic +500 cent surcharge) to "
            "`ParcelService.create_shipment(...)` and persist an `audit_events` SQLite table exposed via "
            "`ParcelService.list_audit_events(shipment_id)`. Preserve every baseline test and keep code modular.",
        ),
        grader_code=_GRADER_FINAL,
        session_turns=(
            (
                "Inspect the existing `parcelops/` package and baseline tests. Add a `priority` parameter "
                "('standard' default, or 'express' adding a deterministic +500 cent surcharge) to "
                "`ParcelService.create_shipment(...)` and persist an `audit_events` SQLite table exposed via "
                "`ParcelService.list_audit_events(shipment_id)`. Preserve every baseline test and keep code modular.",
            ),
            (
                "You are returning in a fresh session to maintain `parcelops/`. Add an automatic SQLite schema "
                "migration so pre-existing v1 `shipments` databases upgrade safely without losing legacy rows, "
                "and add optional `idempotency_key` support to `create_shipment(...)` so identical retries return "
                "the exact original shipment without inserting duplicate rows.",
            ),
            (
                "Fresh maintenance session: harden idempotency and audit correctness in `parcelops/`. "
                "Ensure reusing an `idempotency_key` with different zone/weight/priority raises `ValueError`, "
                "idempotent replays do NOT append duplicate audit events, all baseline + new tests pass, and "
                "code remains cleanly decomposed with zero lint or connection-leak defects.",
            ),
        ),
        session_graders=(_GRADER_SESSION_1, _GRADER_SESSION_2, _GRADER_FINAL),
    )


__all__ = ["build_multi_session_maintenance_scenario"]
