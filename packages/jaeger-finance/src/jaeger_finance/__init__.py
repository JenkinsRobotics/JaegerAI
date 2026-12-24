"""jaeger-finance: standalone SQLite WAL personal finance ledger and advisory analyzer."""

from .analyzer import (
    BillAlert,
    BudgetStatus,
    FinanceAnalyzer,
    RecurringSubscription,
    SpendAnomaly,
)
from .store import (
    AUTO_SPEND_ENABLED,
    Account,
    ApprovalRequiredError,
    AutoSpendForbiddenError,
    Bill,
    Budget,
    FinanceStore,
    MutationProposal,
    Transaction,
)

__all__ = [
    "AUTO_SPEND_ENABLED",
    "Account",
    "ApprovalRequiredError",
    "AutoSpendForbiddenError",
    "Bill",
    "BillAlert",
    "Budget",
    "BudgetStatus",
    "FinanceAnalyzer",
    "FinanceStore",
    "MutationProposal",
    "RecurringSubscription",
    "SpendAnomaly",
    "Transaction",
]
