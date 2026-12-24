"""Conversational agent tools for Personal Life (Finance, Shopping, Travel).

Optional packages (`jaeger-finance`, `jaeger-shopping`, `jaeger-travel`) are NOT in
`--profile core`, so every import is strictly lazy/guarded inside helper functions.
Fail-closed invariants are enforced at every tool boundary:
  - AUTO_SPEND = False
  - AUTO_PURCHASE = False
  - AUTO_BOOKING = False
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from . import ToolRegFn

logger = logging.getLogger(__name__)

AUTO_SPEND: bool = False
AUTO_PURCHASE: bool = False
AUTO_BOOKING: bool = False

_FORBIDDEN_FINANCE = frozenset({"pay", "spend", "transfer", "execute_payment", "auto_spend", "send_money"})
_FORBIDDEN_SHOPPING = frozenset({"buy", "purchase", "checkout", "auto_purchase", "place_order"})
_FORBIDDEN_TRAVEL = frozenset({"book", "reserve", "auto_book", "purchase_ticket", "confirm_booking"})


def _load_finance_pkg() -> Any | None:
    try:
        import jaeger_finance as mod

        return mod
    except ImportError:
        logger.debug("Optional package jaeger-finance is not installed.")
        return None


def _load_shopping_pkg() -> Any | None:
    try:
        import jaeger_shopping as mod

        return mod
    except ImportError:
        logger.debug("Optional package jaeger-shopping is not installed.")
        return None


def _load_travel_pkg() -> Any | None:
    try:
        import jaeger_travel as mod

        return mod
    except ImportError:
        logger.debug("Optional package jaeger-travel is not installed.")
        return None


def _unavailable(package_name: str, guard_flag: str) -> dict[str, Any]:
    return {
        "ok": False,
        "unavailable": True,
        "advisory_only": True,
        guard_flag: False,
        "optional_package": package_name,
        "error": f"Optional package '{package_name}' is not installed in this environment.",
    }


def _current_month(as_of: str | None = None) -> str:
    return str(as_of).strip()[:7] if as_of else date.today().strftime("%Y-%m")


class _StoreLocator:
    """Lazy, thread-safe optional store resolver scoped to a runtime or state_dir."""

    def __init__(self, runtime: Any, *, finance_store: Any = None, shopping_store: Any = None, travel_store: Any = None) -> None:
        self._runtime = runtime
        self._lock = threading.Lock()
        self._cache: dict[str, Any] = {"finance": finance_store, "shopping": shopping_store, "travel": travel_store}

    def _resolve(self, key: str, attr: str, loader: Any, cls_name: str, filename: str) -> tuple[Any | None, Any | None]:
        mod = loader()
        if mod is None:
            return None, None
        existing = self._cache[key] or getattr(self._runtime, attr, None)
        if existing is not None:
            return mod, existing
        with self._lock:
            if self._cache[key] is None:
                sd = getattr(self._runtime, "state_dir", None)
                db_path = (Path(sd) / key / filename) if sd else None
                self._cache[key] = getattr(mod, cls_name)(db_path)
            return mod, self._cache[key]

    def finance(self) -> tuple[Any | None, Any | None]:
        return self._resolve("finance", "finance_store", _load_finance_pkg, "FinanceStore", "ledger.db")

    def shopping(self) -> tuple[Any | None, Any | None]:
        return self._resolve("shopping", "shopping_store", _load_shopping_pkg, "ShoppingStore", "shopping.db")

    def travel(self) -> tuple[Any | None, Any | None]:
        return self._resolve("travel", "travel_store", _load_travel_pkg, "TravelStore", "travel.db")


def _handle_finance_overview(locator: _StoreLocator, args: Mapping[str, Any]) -> dict[str, Any]:
    mod, store = locator.finance()
    if mod is None or store is None:
        return _unavailable("jaeger-finance", "auto_spend_enabled")
    analyzer = mod.FinanceAnalyzer(store)
    action = str(args.get("action") or "summary").strip().lower()
    as_of = str(args["as_of"]).strip() if args.get("as_of") else None
    month = str(args.get("month") or _current_month(as_of)).strip()
    horizon_days = max(1, min(int(args.get("horizon_days") or 14), 180))
    base = {"ok": True, "advisory_only": True, "auto_spend_enabled": AUTO_SPEND and bool(mod.AUTO_SPEND_ENABLED)}

    if action == "accounts":
        rows = [a.to_dict() for a in store.list_accounts()]
        return {**base, "count": len(rows), "accounts": rows}
    if action == "transactions":
        txs = store.list_transactions(
            account_id=str(args["account_id"]).strip() if args.get("account_id") else None,
            category=str(args["category"]).strip() if args.get("category") else None,
            merchant=str(args["merchant"]).strip() if args.get("merchant") else None,
            direction=str(args["direction"]).strip() if args.get("direction") else None,
            start_date=str(args["start_date"]).strip() if args.get("start_date") else None,
            end_date=str(args["end_date"]).strip() if args.get("end_date") else None,
        )
        return {**base, "count": len(txs), "transactions": [t.to_dict() for t in txs]}
    if action == "proposals":
        rows = [p.to_dict() for p in store.list_proposals(status=str(args["status"]).strip() if args.get("status") else None)]
        return {**base, "count": len(rows), "proposals": rows}
    if action == "bills":
        rows = [b.to_dict() for b in analyzer.upcoming_bill_alerts(as_of=as_of, horizon_days=horizon_days)]
        return {**base, "count": len(rows), "upcoming_bills": rows}
    if action == "budgets":
        return {**base, "month": month, "budgets": [b.to_dict() for b in analyzer.monthly_budget_status(month)]}

    summary = analyzer.advisory_summary(month, as_of=as_of)
    pending = [p.to_dict() for p in store.list_proposals(status="pending")]
    summary["upcoming_bills"] = [b.to_dict() for b in analyzer.upcoming_bill_alerts(as_of=as_of, horizon_days=horizon_days)]
    summary["pending_proposals"] = pending
    summary["pending_proposals_count"] = len(pending)
    summary["auto_spend_enabled"] = base["auto_spend_enabled"]
    return {"ok": True, **summary}


def _handle_finance_propose_mutation(locator: _StoreLocator, args: Mapping[str, Any]) -> dict[str, Any]:
    mod, store = locator.finance()
    if mod is None or store is None:
        return _unavailable("jaeger-finance", "auto_spend_enabled")
    action = str(args.get("action") or "").strip().lower()
    if action in _FORBIDDEN_FINANCE:
        return {
            "ok": False,
            "advisory_only": True,
            "auto_spend_enabled": AUTO_SPEND,
            "error": "auto_spend_forbidden",
            "message": "Autonomous spending and external payment execution are strictly forbidden (AUTO_SPEND=False).",
        }
    payload = args.get("payload")
    if not isinstance(payload, Mapping):
        return {"ok": False, "advisory_only": True, "auto_spend_enabled": AUTO_SPEND, "error": "payload object is required"}
    try:
        proposal = store.propose_mutation(action, dict(payload), reason=str(args.get("reason") or "").strip())
    except (ValueError, KeyError) as exc:
        return {"ok": False, "advisory_only": True, "auto_spend_enabled": AUTO_SPEND, "error": str(exc)}
    return {
        "ok": True,
        "advisory_only": True,
        "auto_spend_enabled": AUTO_SPEND,
        "requires_owner_approval": True,
        "applied": False,
        "proposal": proposal.to_dict(),
    }


def _handle_shopping_watchlist(locator: _StoreLocator, args: Mapping[str, Any]) -> dict[str, Any]:
    mod, store = locator.shopping()
    if mod is None or store is None:
        return _unavailable("jaeger-shopping", "auto_purchase_enabled")
    monitor = mod.ShoppingMonitor(store)
    action = str(args.get("action") or "list").strip().lower()
    if action in _FORBIDDEN_SHOPPING:
        return {
            "ok": False,
            "advisory_only": True,
            "auto_purchase_enabled": AUTO_PURCHASE,
            "error": "auto_purchase_forbidden",
            "message": "Autonomous purchasing and checkout are strictly forbidden (AUTO_PURCHASE=False).",
        }
    base = {"ok": True, "advisory_only": True, "auto_purchase_enabled": AUTO_PURCHASE and bool(mod.AUTO_PURCHASE_ENABLED)}
    try:
        if action == "list":
            items = [i.to_dict() for i in store.list_watch_items(active_only=bool(args.get("active_only", True)))]
            return {**base, "count": len(items), "items": items}
        if action == "add":
            item = store.add_watch_item(
                name=str(args.get("name") or ""),
                merchant=str(args.get("merchant") or ""),
                target_price_cents=int(args.get("target_price_cents") or 0),
                url=str(args.get("url") or ""),
                sku=str(args.get("sku") or ""),
                currency=str(args.get("currency") or "USD"),
                notes=str(args.get("notes") or ""),
            )
            return {**base, "item": item.to_dict()}
        if action == "snapshot":
            snap = store.record_price_snapshot(
                item_id=str(args.get("item_id") or ""),
                price_cents=int(args.get("price_cents") or 0),
                in_stock=bool(args.get("in_stock", True)),
                source=str(args.get("source") or "tool"),
                notes=str(args.get("notes") or ""),
            )
            return {**base, "snapshot": snap.to_dict(), "stats": monitor.price_history_stats(snap.item_id).to_dict()}
        if action == "stats":
            return {**base, "stats": monitor.price_history_stats(str(args.get("item_id") or "")).to_dict()}
        if action == "alerts":
            as_of = str(args["as_of"]).strip() if args.get("as_of") else None
            return {**base, **monitor.advisory_digest(as_of=as_of)}
        if action == "orders":
            orders = [
                o.to_dict()
                for o in store.list_orders(
                    status=str(args["status"]).strip() if args.get("status") else None,
                    merchant=str(args["merchant"]).strip() if args.get("merchant") else None,
                )
            ]
            return {**base, "count": len(orders), "orders": orders}
        if action == "record_order":
            order = store.record_order(
                merchant=str(args.get("merchant") or ""),
                item_name=str(args.get("item_name") or args.get("name") or ""),
                total_cents=int(args.get("total_cents") or 0),
                purchased_at=str(args.get("purchased_at") or date.today().isoformat()),
                order_number=str(args.get("order_number") or ""),
                return_window_days=int(args.get("return_window_days") or 30),
                warranty_months=int(args.get("warranty_months") or 12),
                notes=str(args.get("notes") or ""),
            )
            return {**base, "order": order.to_dict()}
        if action == "deactivate":
            return {**base, "item": store.deactivate_watch_item(str(args.get("item_id") or "")).to_dict()}
    except (ValueError, KeyError) as exc:
        return {"ok": False, "advisory_only": True, "auto_purchase_enabled": AUTO_PURCHASE, "error": str(exc)}
    return {"ok": False, "advisory_only": True, "auto_purchase_enabled": AUTO_PURCHASE, "error": f"Unsupported shopping action: {action!r}"}


def _handle_travel_itinerary(locator: _StoreLocator, args: Mapping[str, Any]) -> dict[str, Any]:
    mod, store = locator.travel()
    if mod is None or store is None:
        return _unavailable("jaeger-travel", "auto_booking_enabled")
    planner = mod.TravelPlanner(store)
    action = str(args.get("action") or "list_trips").strip().lower()
    if action in _FORBIDDEN_TRAVEL:
        return {
            "ok": False,
            "advisory_only": True,
            "auto_booking_enabled": AUTO_BOOKING,
            "error": "auto_booking_forbidden",
            "message": "Autonomous travel booking and paid reservations are strictly forbidden (AUTO_BOOKING=False).",
        }
    base = {"ok": True, "advisory_only": True, "auto_booking_enabled": AUTO_BOOKING and bool(mod.AUTO_BOOKING_ENABLED)}
    try:
        if action == "list_trips":
            trips = [t.to_dict() for t in store.list_trips(status=str(args["status"]).strip() if args.get("status") else None)]
            return {**base, "count": len(trips), "trips": trips}
        if action == "create_trip":
            trip = store.create_trip(
                name=str(args.get("name") or ""),
                destination=str(args.get("destination") or ""),
                start_date=str(args.get("start_date") or ""),
                end_date=str(args.get("end_date") or ""),
                home_timezone=str(args.get("home_timezone") or "UTC"),
                notes=str(args.get("notes") or ""),
            )
            return {**base, "trip": trip.to_dict()}
        if action == "add_segment":
            seg = store.add_segment(
                trip_id=str(args.get("trip_id") or ""),
                segment_type=str(args.get("segment_type") or ""),
                title=str(args.get("title") or ""),
                start_at=str(args.get("start_at") or ""),
                start_tz=str(args.get("start_tz") or "UTC"),
                end_at=str(args.get("end_at") or ""),
                end_tz=str(args["end_tz"]).strip() if args.get("end_tz") else None,
                provider=str(args.get("provider") or ""),
                confirmation_code=str(args.get("confirmation_code") or ""),
                origin=str(args.get("origin") or ""),
                destination=str(args.get("destination") or ""),
                location=str(args.get("location") or ""),
                notes=str(args.get("notes") or ""),
            )
            return {**base, "segment": seg.to_dict()}
        if action in ("brief", "timeline"):
            disp_tz = str(args["display_timezone"]).strip() if args.get("display_timezone") else None
            return {**base, **planner.trip_brief(str(args.get("trip_id") or ""), display_timezone=disp_tz)}
        if action == "conflicts":
            conflicts = [c.to_dict() for c in planner.detect_conflicts(str(args.get("trip_id") or ""))]
            return {**base, "count": len(conflicts), "conflicts": conflicts}
        if action == "packing_generate":
            items = planner.generate_packing_checklist(
                str(args.get("trip_id") or ""),
                climate=str(args.get("climate") or "temperate"),
                international=bool(args.get("international", False)),
                business=bool(args.get("business", False)),
                persist=bool(args.get("persist", True)),
            )
            return {**base, "count": len(items), "items": [i.to_dict() for i in items]}
        if action == "packing_list":
            trip_id = str(args.get("trip_id") or "")
            return {**base, "items": [i.to_dict() for i in store.list_packing_items(trip_id)], "progress": planner.packing_progress(trip_id)}
        if action == "packing_toggle":
            item = store.set_packing_item_packed(str(args.get("item_id") or ""), bool(args.get("packed", True)))
            return {**base, "item": item.to_dict()}
    except (ValueError, KeyError) as exc:
        return {"ok": False, "advisory_only": True, "auto_booking_enabled": AUTO_BOOKING, "error": str(exc)}
    return {"ok": False, "advisory_only": True, "auto_booking_enabled": AUTO_BOOKING, "error": f"Unsupported travel action: {action!r}"}


def register_personal_life_tools(
    runtime: Any,
    reg: ToolRegFn,
    *,
    finance_store: Any = None,
    shopping_store: Any = None,
    travel_store: Any = None,
) -> None:
    """Register advisory Personal Life tools (Finance, Shopping, Travel) with fail-closed guards."""
    locator = _StoreLocator(runtime, finance_store=finance_store, shopping_store=shopping_store, travel_store=travel_store)

    reg(
        "finance_overview",
        "Read-only personal finance advisory overview: accounts, monthly budgets, recurring subscriptions, upcoming bill alerts, spend anomalies, and pending approval proposals (AUTO_SPEND=False).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summary", "accounts", "transactions", "bills", "budgets", "proposals"], "default": "summary"},
                "month": {"type": "string", "description": "YYYY-MM month for budget status"},
                "as_of": {"type": "string", "description": "Optional YYYY-MM-DD reference date"},
                "horizon_days": {"type": "integer", "default": 14, "minimum": 1, "maximum": 180},
                "account_id": {"type": "string"},
                "category": {"type": "string"},
                "merchant": {"type": "string"},
                "direction": {"type": "string", "enum": ["debit", "credit"]},
                "status": {"type": "string"},
            },
        },
        lambda args: _handle_finance_overview(locator, args),
        read_only=True,
        source="jaeger-finance",
    )
    reg(
        "finance_propose_mutation",
        "Stage a pending local ledger mutation proposal (`set_budget`, `adjust_balance`, `mark_bill_paid`, `cancel_bill`) for explicit owner approval. Never executes autonomous spending (AUTO_SPEND=False).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "payload": {"type": "object"},
                "reason": {"type": "string"},
            },
            "required": ["action", "payload"],
        },
        lambda args: _handle_finance_propose_mutation(locator, args),
        read_only=False,
        source="jaeger-finance",
    )
    reg(
        "shopping_watchlist",
        "Manage the local SQLite price watchlist, price snapshots, price-drop alerts, and order return/warranty deadlines. Strictly advisory; never auto-purchases (AUTO_PURCHASE=False).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add", "snapshot", "stats", "alerts", "orders", "record_order", "deactivate"], "default": "list"},
                "item_id": {"type": "string"},
                "name": {"type": "string"},
                "item_name": {"type": "string"},
                "merchant": {"type": "string"},
                "target_price_cents": {"type": "integer"},
                "price_cents": {"type": "integer"},
                "total_cents": {"type": "integer"},
                "in_stock": {"type": "boolean", "default": True},
                "url": {"type": "string"},
                "sku": {"type": "string"},
                "currency": {"type": "string", "default": "USD"},
                "purchased_at": {"type": "string"},
                "order_number": {"type": "string"},
                "return_window_days": {"type": "integer", "default": 30},
                "warranty_months": {"type": "integer", "default": 12},
                "as_of": {"type": "string"},
                "status": {"type": "string"},
                "active_only": {"type": "boolean", "default": True},
                "notes": {"type": "string"},
            },
        },
        lambda args: _handle_shopping_watchlist(locator, args),
        read_only=False,
        source="jaeger-shopping",
    )
    reg(
        "travel_itinerary",
        "Manage trips, timezone-aware itinerary segments, conflict checks, and packing checklists in local SQLite. Strictly advisory; never auto-books (AUTO_BOOKING=False).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list_trips", "create_trip", "add_segment", "brief", "timeline", "conflicts", "packing_generate", "packing_list", "packing_toggle"],
                    "default": "list_trips",
                },
                "trip_id": {"type": "string"},
                "item_id": {"type": "string"},
                "name": {"type": "string"},
                "destination": {"type": "string"},
                "start_date": {"type": "string"},
                "end_date": {"type": "string"},
                "home_timezone": {"type": "string", "default": "UTC"},
                "display_timezone": {"type": "string"},
                "segment_type": {"type": "string", "enum": ["flight", "lodging", "ground_transport", "activity"]},
                "title": {"type": "string"},
                "start_at": {"type": "string"},
                "start_tz": {"type": "string"},
                "end_at": {"type": "string"},
                "end_tz": {"type": "string"},
                "provider": {"type": "string"},
                "confirmation_code": {"type": "string"},
                "origin": {"type": "string"},
                "location": {"type": "string"},
                "climate": {"type": "string", "default": "temperate"},
                "international": {"type": "boolean", "default": False},
                "business": {"type": "boolean", "default": False},
                "packed": {"type": "boolean", "default": True},
                "persist": {"type": "boolean", "default": True},
                "status": {"type": "string"},
                "notes": {"type": "string"},
            },
        },
        lambda args: _handle_travel_itinerary(locator, args),
        read_only=False,
        source="jaeger-travel",
    )


__all__ = ["AUTO_BOOKING", "AUTO_PURCHASE", "AUTO_SPEND", "register_personal_life_tools"]
