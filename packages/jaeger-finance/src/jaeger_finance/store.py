"""Embedded SQLite WAL personal finance ledger with fail-closed approval gates."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Self

AUTO_SPEND_ENABLED: bool = False

_VALID_DIRECTIONS = frozenset({"debit", "credit"})
_VALID_ACCOUNT_TYPES = frozenset({"checking", "savings", "credit", "cash", "investment"})
_VALID_BILL_STATUSES = frozenset({"unpaid", "paid", "cancelled"})
_VALID_CADENCES = frozenset({"weekly", "biweekly", "monthly", "quarterly", "annual", "once"})
_VALID_PROPOSAL_ACTIONS = frozenset({"set_budget", "adjust_balance", "mark_bill_paid", "cancel_bill"})


class ApprovalRequiredError(PermissionError):
    """Raised when a protected financial mutation lacks explicit owner approval."""


class AutoSpendForbiddenError(PermissionError):
    """Raised whenever autonomous spending or external transfer execution is attempted."""


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _normalize_date(value: str | date | datetime) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if len(text) == 10:
        date.fromisoformat(text)
        return text
    parsed = datetime.fromisoformat(text)
    return parsed.date().isoformat()


def _normalize_month(value: str) -> str:
    text = value.strip()
    if len(text) != 7 or text[4] != "-":
        raise ValueError(f"Month must be YYYY-MM, got {value!r}")
    year, month = int(text[:4]), int(text[5:7])
    if not (1 <= month <= 12) or year < 1970:
        raise ValueError(f"Invalid YYYY-MM month: {value!r}")
    return f"{year:04d}-{month:02d}"


@dataclass(slots=True)
class Account:
    account_id: str
    name: str
    account_type: str
    currency: str
    balance_cents: int
    institution: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Transaction:
    tx_id: str
    account_id: str
    merchant: str
    category: str
    amount_cents: int
    direction: str
    occurred_at: str
    notes: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Budget:
    budget_id: str
    category: str
    month: str
    limit_cents: int
    currency: str = "USD"
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Bill:
    bill_id: str
    name: str
    merchant: str
    category: str
    amount_cents: int
    currency: str
    due_date: str
    cadence: str
    status: str = "unpaid"
    account_id: str | None = None
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MutationProposal:
    proposal_id: str
    action: str
    payload: dict[str, Any]
    reason: str
    status: str
    approver: str = ""
    created_at: str = ""
    decided_at: str = ""
    applied_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FinanceStore:
    """Thread-safe SQLite WAL ledger for personal accounts, transactions, budgets, and bills."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            resolved = Path.home() / ".jaeger" / "finance" / "ledger.db"
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = str(resolved)
        elif str(db_path) == ":memory:":
            self._db_path = ":memory:"
        else:
            resolved = Path(db_path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = str(resolved)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @property
    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0]).lower() if row else ""

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    account_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    account_type TEXT NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    balance_cents INTEGER NOT NULL DEFAULT 0,
                    institution TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS transactions (
                    tx_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(account_id),
                    merchant TEXT NOT NULL,
                    category TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    direction TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tx_occurred ON transactions(occurred_at);
                CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category);
                CREATE INDEX IF NOT EXISTS idx_tx_merchant ON transactions(merchant);

                CREATE TABLE IF NOT EXISTS budgets (
                    budget_id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    month TEXT NOT NULL,
                    limit_cents INTEGER NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(category, month)
                );

                CREATE TABLE IF NOT EXISTS bills (
                    bill_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    merchant TEXT NOT NULL,
                    category TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    due_date TEXT NOT NULL,
                    cadence TEXT NOT NULL DEFAULT 'monthly',
                    status TEXT NOT NULL DEFAULT 'unpaid',
                    account_id TEXT REFERENCES accounts(account_id),
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bills_due ON bills(due_date);

                CREATE TABLE IF NOT EXISTS mutation_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    approver TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    decided_at TEXT NOT NULL DEFAULT '',
                    applied_at TEXT NOT NULL DEFAULT ''
                );
                """
            )
            self._conn.commit()

    # --- Accounts & Transactions ---

    def create_account(
        self,
        name: str,
        account_type: str = "checking",
        *,
        currency: str = "USD",
        balance_cents: int = 0,
        institution: str = "",
        account_id: str | None = None,
    ) -> Account:
        if not name.strip():
            raise ValueError("Account name cannot be empty")
        acct_type = account_type.strip().lower()
        if acct_type not in _VALID_ACCOUNT_TYPES:
            raise ValueError(f"Unsupported account_type: {account_type!r}")
        now = _utc_now_iso()
        aid = account_id or f"acct_{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO accounts (
                    account_id, name, account_type, currency, balance_cents,
                    institution, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (aid, name.strip(), acct_type, currency.upper(), int(balance_cents), institution.strip(), now, now),
            )
            self._conn.commit()
        return self.get_account(aid)

    def get_account(self, account_id: str) -> Account:
        with self._lock:
            row = self._conn.execute("SELECT * FROM accounts WHERE account_id = ?", (account_id,)).fetchone()
        if row is None:
            raise KeyError(f"Account not found: {account_id}")
        return Account(**dict(row))

    def list_accounts(self) -> list[Account]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM accounts ORDER BY name ASC").fetchall()
        return [Account(**dict(r)) for r in rows]

    def record_transaction(
        self,
        account_id: str,
        merchant: str,
        category: str,
        amount_cents: int,
        occurred_at: str | date | datetime,
        *,
        direction: str = "debit",
        notes: str = "",
        metadata: dict[str, Any] | None = None,
        update_balance: bool = True,
        tx_id: str | None = None,
    ) -> Transaction:
        if amount_cents <= 0:
            raise ValueError("amount_cents must be positive")
        dir_norm = direction.strip().lower()
        if dir_norm not in _VALID_DIRECTIONS:
            raise ValueError(f"direction must be 'debit' or 'credit', got {direction!r}")
        if not merchant.strip() or not category.strip():
            raise ValueError("merchant and category cannot be empty")

        occ = _normalize_date(occurred_at)
        tid = tx_id or f"tx_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        meta_json = json.dumps(metadata or {}, sort_keys=True)
        delta = -int(amount_cents) if dir_norm == "debit" else int(amount_cents)

        with self._lock:
            self.get_account(account_id)
            self._conn.execute(
                """
                INSERT INTO transactions (
                    tx_id, account_id, merchant, category, amount_cents,
                    direction, occurred_at, notes, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tid, account_id, merchant.strip(), category.strip().lower(), int(amount_cents), dir_norm, occ, notes, meta_json, now),
            )
            if update_balance:
                self._conn.execute(
                    "UPDATE accounts SET balance_cents = balance_cents + ?, updated_at = ? WHERE account_id = ?",
                    (delta, now, account_id),
                )
            self._conn.commit()
        return self.get_transaction(tid)

    def get_transaction(self, tx_id: str) -> Transaction:
        with self._lock:
            row = self._conn.execute("SELECT * FROM transactions WHERE tx_id = ?", (tx_id,)).fetchone()
        if row is None:
            raise KeyError(f"Transaction not found: {tx_id}")
        return self._row_to_transaction(row)

    def list_transactions(
        self,
        *,
        account_id: str | None = None,
        category: str | None = None,
        merchant: str | None = None,
        direction: str | None = None,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
    ) -> list[Transaction]:
        clauses: list[str] = []
        params: list[Any] = []
        if account_id:
            clauses.append("account_id = ?")
            params.append(account_id)
        if category:
            clauses.append("category = ?")
            params.append(category.strip().lower())
        if merchant:
            clauses.append("LOWER(merchant) = LOWER(?)")
            params.append(merchant.strip())
        if direction:
            clauses.append("direction = ?")
            params.append(direction.strip().lower())
        if start_date:
            clauses.append("occurred_at >= ?")
            params.append(_normalize_date(start_date))
        if end_date:
            clauses.append("occurred_at <= ?")
            params.append(_normalize_date(end_date))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM transactions {where} ORDER BY occurred_at ASC, tx_id ASC",
                params,
            ).fetchall()
        return [self._row_to_transaction(r) for r in rows]

    # --- Budgets & Bills ---

    def set_budget(
        self,
        category: str,
        month: str,
        limit_cents: int,
        *,
        currency: str = "USD",
        owner_approved: bool = False,
    ) -> Budget:
        if not owner_approved:
            raise ApprovalRequiredError("Setting or updating a budget requires explicit owner_approved=True")
        cat = category.strip().lower()
        if not cat:
            raise ValueError("Budget category cannot be empty")
        if limit_cents < 0:
            raise ValueError("Budget limit_cents must be non-negative")
        norm_month = _normalize_month(month)
        now = _utc_now_iso()
        bid = f"bdg_{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO budgets (budget_id, category, month, limit_cents, currency, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(category, month) DO UPDATE SET
                    limit_cents = excluded.limit_cents,
                    currency = excluded.currency,
                    updated_at = excluded.updated_at
                """,
                (bid, cat, norm_month, int(limit_cents), currency.upper(), now, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM budgets WHERE category = ? AND month = ?",
                (cat, norm_month),
            ).fetchone()
        return Budget(**dict(row))

    def list_budgets(self, month: str | None = None) -> list[Budget]:
        with self._lock:
            if month:
                rows = self._conn.execute(
                    "SELECT * FROM budgets WHERE month = ? ORDER BY category ASC",
                    (_normalize_month(month),),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM budgets ORDER BY month DESC, category ASC").fetchall()
        return [Budget(**dict(r)) for r in rows]

    def add_bill(
        self,
        name: str,
        merchant: str,
        category: str,
        amount_cents: int,
        due_date: str | date,
        *,
        cadence: str = "monthly",
        currency: str = "USD",
        account_id: str | None = None,
        notes: str = "",
    ) -> Bill:
        if amount_cents <= 0:
            raise ValueError("Bill amount_cents must be positive")
        cad = cadence.strip().lower()
        if cad not in _VALID_CADENCES:
            raise ValueError(f"Unsupported cadence: {cadence!r}")
        now = _utc_now_iso()
        bid = f"bill_{uuid.uuid4().hex[:12]}"
        due = _normalize_date(due_date)
        with self._lock:
            if account_id:
                self.get_account(account_id)
            self._conn.execute(
                """
                INSERT INTO bills (
                    bill_id, name, merchant, category, amount_cents, currency,
                    due_date, cadence, status, account_id, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unpaid', ?, ?, ?, ?)
                """,
                (bid, name.strip(), merchant.strip(), category.strip().lower(), int(amount_cents), currency.upper(), due, cad, account_id, notes, now, now),
            )
            self._conn.commit()
        return self.get_bill(bid)

    def get_bill(self, bill_id: str) -> Bill:
        with self._lock:
            row = self._conn.execute("SELECT * FROM bills WHERE bill_id = ?", (bill_id,)).fetchone()
        if row is None:
            raise KeyError(f"Bill not found: {bill_id}")
        return Bill(**dict(row))

    def list_bills(self, status: str | None = None) -> list[Bill]:
        with self._lock:
            if status:
                st = status.strip().lower()
                if st not in _VALID_BILL_STATUSES:
                    raise ValueError(f"Unsupported bill status: {status!r}")
                rows = self._conn.execute(
                    "SELECT * FROM bills WHERE status = ? ORDER BY due_date ASC", (st,)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM bills ORDER BY due_date ASC").fetchall()
        return [Bill(**dict(r)) for r in rows]

    def mark_bill_paid(self, bill_id: str, *, owner_approved: bool = False) -> Bill:
        if not owner_approved:
            raise ApprovalRequiredError("Marking a bill as paid requires explicit owner_approved=True")
        now = _utc_now_iso()
        with self._lock:
            self.get_bill(bill_id)
            self._conn.execute(
                "UPDATE bills SET status = 'paid', updated_at = ? WHERE bill_id = ?",
                (now, bill_id),
            )
            self._conn.commit()
        return self.get_bill(bill_id)

    # --- Fail-Closed Approval Proposal Workflow ---

    def propose_mutation(self, action: str, payload: dict[str, Any], reason: str = "") -> MutationProposal:
        act = action.strip().lower()
        if act not in _VALID_PROPOSAL_ACTIONS:
            raise ValueError(f"Unsupported mutation action: {action!r}")
        pid = f"prop_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO mutation_proposals (
                    proposal_id, action, payload_json, reason, status, created_at
                ) VALUES (?, ?, ?, ?, 'pending', ?)
                """,
                (pid, act, json.dumps(payload, sort_keys=True), reason.strip(), now),
            )
            self._conn.commit()
        return self.get_proposal(pid)

    def get_proposal(self, proposal_id: str) -> MutationProposal:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM mutation_proposals WHERE proposal_id = ?", (proposal_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"Proposal not found: {proposal_id}")
        return self._row_to_proposal(row)

    def list_proposals(self, status: str | None = None) -> list[MutationProposal]:
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT * FROM mutation_proposals WHERE status = ? ORDER BY created_at ASC",
                    (status.strip().lower(),),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM mutation_proposals ORDER BY created_at ASC").fetchall()
        return [self._row_to_proposal(r) for r in rows]

    def approve_mutation(self, proposal_id: str, *, approver: str = "owner") -> MutationProposal:
        now = _utc_now_iso()
        with self._lock:
            prop = self.get_proposal(proposal_id)
            if prop.status != "pending":
                raise ValueError(f"Proposal {proposal_id} is {prop.status}, expected pending")
            self._conn.execute(
                "UPDATE mutation_proposals SET status = 'approved', approver = ?, decided_at = ? WHERE proposal_id = ?",
                (approver.strip() or "owner", now, proposal_id),
            )
            self._conn.commit()
        return self.get_proposal(proposal_id)

    def reject_mutation(self, proposal_id: str, *, approver: str = "owner") -> MutationProposal:
        now = _utc_now_iso()
        with self._lock:
            prop = self.get_proposal(proposal_id)
            if prop.status != "pending":
                raise ValueError(f"Proposal {proposal_id} is {prop.status}, expected pending")
            self._conn.execute(
                "UPDATE mutation_proposals SET status = 'rejected', approver = ?, decided_at = ? WHERE proposal_id = ?",
                (approver.strip() or "owner", now, proposal_id),
            )
            self._conn.commit()
        return self.get_proposal(proposal_id)

    def apply_mutation(self, proposal_id: str) -> dict[str, Any]:
        with self._lock:
            prop = self.get_proposal(proposal_id)
            if prop.status != "approved":
                raise ApprovalRequiredError(
                    f"Cannot apply proposal {proposal_id} in status {prop.status!r}; explicit approval required"
                )
            p = prop.payload
            if prop.action == "set_budget":
                result: dict[str, Any] = self.set_budget(
                    p["category"],
                    p["month"],
                    int(p["limit_cents"]),
                    currency=p.get("currency", "USD"),
                    owner_approved=True,
                ).to_dict()
            elif prop.action == "adjust_balance":
                now = _utc_now_iso()
                self.get_account(p["account_id"])
                self._conn.execute(
                    "UPDATE accounts SET balance_cents = balance_cents + ?, updated_at = ? WHERE account_id = ?",
                    (int(p["delta_cents"]), now, p["account_id"]),
                )
                result = self.get_account(p["account_id"]).to_dict()
            elif prop.action == "mark_bill_paid":
                result = self.mark_bill_paid(p["bill_id"], owner_approved=True).to_dict()
            elif prop.action == "cancel_bill":
                now = _utc_now_iso()
                self.get_bill(p["bill_id"])
                self._conn.execute(
                    "UPDATE bills SET status = 'cancelled', updated_at = ? WHERE bill_id = ?",
                    (now, p["bill_id"]),
                )
                result = self.get_bill(p["bill_id"]).to_dict()
            else:
                raise ValueError(f"Unhandled proposal action: {prop.action!r}")

            applied_at = _utc_now_iso()
            self._conn.execute(
                "UPDATE mutation_proposals SET status = 'applied', applied_at = ? WHERE proposal_id = ?",
                (applied_at, proposal_id),
            )
            self._conn.commit()
            return {"proposal_id": proposal_id, "action": prop.action, "applied_at": applied_at, "result": result}

    def execute_external_payment(self, *_: Any, **__: Any) -> None:
        """Fail-closed guard: jaeger-finance is advisory only and never executes external spending."""
        raise AutoSpendForbiddenError(
            "Autonomous spending and external payment execution are strictly forbidden (AUTO_SPEND_ENABLED=False)."
        )

    @staticmethod
    def _row_to_transaction(row: sqlite3.Row) -> Transaction:
        data = dict(row)
        metadata = json.loads(data.pop("metadata_json", "{}"))
        return Transaction(**data, metadata=metadata)

    @staticmethod
    def _row_to_proposal(row: sqlite3.Row) -> MutationProposal:
        data = dict(row)
        payload = json.loads(data.pop("payload_json", "{}"))
        return MutationProposal(**data, payload=payload)
