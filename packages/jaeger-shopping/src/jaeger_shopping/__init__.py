"""jaeger-shopping: standalone SQLite WAL price watchlist and purchase/warranty ledger."""

from .monitor import DeadlineAlert, PriceAlert, PriceStats, ShoppingMonitor
from .store import (
    AUTO_PURCHASE_ENABLED,
    AutoPurchaseForbiddenError,
    OrderRecord,
    PriceSnapshot,
    PurchaseRecommendation,
    ShoppingStore,
    WatchItem,
)

__all__ = [
    "AUTO_PURCHASE_ENABLED",
    "AutoPurchaseForbiddenError",
    "DeadlineAlert",
    "OrderRecord",
    "PriceAlert",
    "PriceSnapshot",
    "PriceStats",
    "PurchaseRecommendation",
    "ShoppingMonitor",
    "ShoppingStore",
    "WatchItem",
]
