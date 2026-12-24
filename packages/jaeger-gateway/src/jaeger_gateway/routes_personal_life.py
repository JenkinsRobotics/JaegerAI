"""Personal Life HTTP routes (`/v1/life/finance/*`, `/v1/life/shopping/*`, `/v1/life/travel/*`).

Optional packages (`jaeger-finance`, `jaeger-shopping`, `jaeger-travel`) are NOT in
`--profile core` and are imported lazily inside helper functions so `jaeger-gateway`
stays portable-core clean. All routes enforce owner access and preserve fail-closed
guards (`AUTO_SPEND=False`, `AUTO_PURCHASE=False`, `AUTO_BOOKING=False`).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from aiohttp import web

from .routes_helpers import is_owner_actor, owner_local_only, strict_json_object

logger = logging.getLogger(__name__)

NO_STORE = {"Cache-Control": "no-store"}
AUTO_SPEND: bool = False
AUTO_PURCHASE: bool = False
AUTO_BOOKING: bool = False


def _load_pkg(name: str) -> Any | None:
    try:
        return __import__(name)
    except ImportError:
        logger.debug("Optional personal-life package %s is not installed.", name)
        return None


def _json(payload: dict[str, Any], *, status: int = 200) -> web.Response:
    return web.json_response(payload, status=status, headers=NO_STORE)


def _require_owner(request: web.Request, *, local_only: bool = False) -> web.Response | None:
    if local_only:
        return None if owner_local_only(request) else _json({"ok": False, "error": "Local owner access required."}, status=403)
    return None if is_owner_actor(request) else _json({"ok": False, "error": "Owner access required."}, status=403)


def _forbid_auto(flag_key: str, error_code: str, message: str) -> Callable[[web.Request], Any]:
    async def _handler(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        return _json({"ok": False, "advisory_only": True, flag_key: False, "error": error_code, "message": message}, status=403)

    return _handler


class _LifeStores:
    """Thread-safe lazy container for optional Personal Life SQLite stores."""

    def __init__(
        self,
        *,
        state_dir: Path | str | None = None,
        finance_store: Any = None,
        shopping_store: Any = None,
        travel_store: Any = None,
    ) -> None:
        self._state_dir = Path(state_dir) if state_dir is not None else None
        self._lock = threading.Lock()
        self._cache: dict[str, Any] = {
            "finance": finance_store,
            "shopping": shopping_store,
            "travel": travel_store,
        }

    def _open(self, key: str, pkg_name: str, cls_name: str, filename: str) -> tuple[Any | None, Any | None]:
        mod = _load_pkg(pkg_name)
        if mod is None:
            return None, None
        if self._cache[key] is None:
            with self._lock:
                if self._cache[key] is None:
                    path = (self._state_dir / key / filename) if self._state_dir is not None else None
                    self._cache[key] = getattr(mod, cls_name)(path)
        return mod, self._cache[key]

    def finance(self) -> tuple[Any | None, Any | None]:
        return self._open("finance", "jaeger_finance", "FinanceStore", "ledger.db")

    def shopping(self) -> tuple[Any | None, Any | None]:
        return self._open("shopping", "jaeger_shopping", "ShoppingStore", "shopping.db")

    def travel(self) -> tuple[Any | None, Any | None]:
        return self._open("travel", "jaeger_travel", "TravelStore", "travel.db")


async def _run_store_op(fn: Callable[[], dict[str, Any]], *, success_status: int = 200) -> web.Response:
    try:
        payload = await asyncio.to_thread(fn)
    except KeyError as exc:
        return _json({"ok": False, "error": str(exc)}, status=404)
    except PermissionError as exc:
        return _json({"ok": False, "error": str(exc)}, status=403)
    except ValueError as exc:
        return _json({"ok": False, "error": str(exc)}, status=400)
    if payload.get("_not_installed"):
        pkg = payload["_not_installed"]
        return _json({"ok": False, "unavailable": True, "optional_package": pkg, "error": f"Package '{pkg}' is not installed."}, status=501)
    return _json(payload, status=success_status)


def _register_finance_routes(app: web.Application, stores: _LifeStores) -> None:
    async def overview(request: web.Request) -> web.Response:
        if (denied := _require_owner(request)) is not None:
            return denied
        as_of = (request.query.get("as_of") or "").strip() or None
        month = (request.query.get("month") or (as_of[:7] if as_of else date.today().strftime("%Y-%m"))).strip()
        try:
            horizon = max(1, min(int(request.query.get("horizon_days") or 14), 180))
        except ValueError:
            return _json({"ok": False, "error": "horizon_days must be an integer"}, status=400)

        def _work() -> dict[str, Any]:
            mod, store = stores.finance()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-finance"}
            analyzer = mod.FinanceAnalyzer(store)
            summary = analyzer.advisory_summary(month, as_of=as_of)
            summary["upcoming_bills"] = [b.to_dict() for b in analyzer.upcoming_bill_alerts(as_of=as_of, horizon_days=horizon)]
            summary["pending_proposals"] = [p.to_dict() for p in store.list_proposals(status="pending")]
            summary["auto_spend_enabled"] = AUTO_SPEND and bool(mod.AUTO_SPEND_ENABLED)
            return {"ok": True, **summary}

        return await _run_store_op(_work)

    async def list_accounts(request: web.Request) -> web.Response:
        if (denied := _require_owner(request)) is not None:
            return denied

        def _work() -> dict[str, Any]:
            mod, store = stores.finance()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-finance"}
            items = [a.to_dict() for a in store.list_accounts()]
            return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "count": len(items), "accounts": items}

        return await _run_store_op(_work)

    async def create_account(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body

        def _work() -> dict[str, Any]:
            mod, store = stores.finance()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-finance"}
            acct = store.create_account(
                name=str(body.get("name") or ""),
                account_type=str(body.get("account_type") or "checking"),
                currency=str(body.get("currency") or "USD"),
                balance_cents=int(body.get("balance_cents") or 0),
                institution=str(body.get("institution") or ""),
            )
            return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "account": acct.to_dict()}

        return await _run_store_op(_work, success_status=201)

    async def record_transaction(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body

        def _work() -> dict[str, Any]:
            mod, store = stores.finance()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-finance"}
            tx = store.record_transaction(
                account_id=str(body.get("account_id") or ""),
                merchant=str(body.get("merchant") or ""),
                category=str(body.get("category") or ""),
                amount_cents=int(body.get("amount_cents") or 0),
                occurred_at=str(body.get("occurred_at") or date.today().isoformat()),
                direction=str(body.get("direction") or "debit"),
                notes=str(body.get("notes") or ""),
            )
            return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "transaction": tx.to_dict()}

        return await _run_store_op(_work, success_status=201)

    async def list_proposals(request: web.Request) -> web.Response:
        if (denied := _require_owner(request)) is not None:
            return denied
        status = (request.query.get("status") or "").strip() or None

        def _work() -> dict[str, Any]:
            mod, store = stores.finance()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-finance"}
            items = [p.to_dict() for p in store.list_proposals(status=status)]
            return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "count": len(items), "proposals": items}

        return await _run_store_op(_work)

    async def create_proposal(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        payload = body.get("payload")
        if not isinstance(payload, dict):
            return _json({"ok": False, "error": "payload must be an object"}, status=400)

        def _work() -> dict[str, Any]:
            mod, store = stores.finance()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-finance"}
            prop = store.propose_mutation(str(body.get("action") or ""), payload, reason=str(body.get("reason") or ""))
            return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "requires_owner_approval": True, "proposal": prop.to_dict()}

        return await _run_store_op(_work, success_status=201)

    async def decide_proposal(request: web.Request, decision: str) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        pid = request.match_info["proposal_id"]

        def _work() -> dict[str, Any]:
            mod, store = stores.finance()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-finance"}
            if decision == "approve":
                return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "proposal": store.approve_mutation(pid, approver="owner").to_dict()}
            if decision == "reject":
                return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "proposal": store.reject_mutation(pid, approver="owner").to_dict()}
            return {"ok": True, "auto_spend_enabled": AUTO_SPEND, "applied": store.apply_mutation(pid)}

        return await _run_store_op(_work)

    async def approve_proposal(request: web.Request) -> web.Response:
        return await decide_proposal(request, "approve")

    async def reject_proposal(request: web.Request) -> web.Response:
        return await decide_proposal(request, "reject")

    async def apply_proposal(request: web.Request) -> web.Response:
        return await decide_proposal(request, "apply")

    app.router.add_get("/v1/life/finance/overview", overview)
    app.router.add_get("/v1/life/finance/accounts", list_accounts)
    app.router.add_post("/v1/life/finance/accounts", create_account)
    app.router.add_post("/v1/life/finance/transactions", record_transaction)
    app.router.add_get("/v1/life/finance/proposals", list_proposals)
    app.router.add_post("/v1/life/finance/proposals", create_proposal)
    app.router.add_post("/v1/life/finance/proposals/{proposal_id}/approve", approve_proposal)
    app.router.add_post("/v1/life/finance/proposals/{proposal_id}/reject", reject_proposal)
    app.router.add_post("/v1/life/finance/proposals/{proposal_id}/apply", apply_proposal)
    app.router.add_post(
        "/v1/life/finance/pay",
        _forbid_auto("auto_spend_enabled", "auto_spend_forbidden", "Autonomous spending is strictly forbidden (AUTO_SPEND=False)."),
    )


def _register_shopping_routes(app: web.Application, stores: _LifeStores) -> None:
    async def list_watchlist(request: web.Request) -> web.Response:
        if (denied := _require_owner(request)) is not None:
            return denied
        active_only = (request.query.get("active_only") or "true").strip().lower() != "false"

        def _work() -> dict[str, Any]:
            mod, store = stores.shopping()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-shopping"}
            items = [i.to_dict() for i in store.list_watch_items(active_only=active_only)]
            return {"ok": True, "advisory_only": True, "auto_purchase_enabled": AUTO_PURCHASE, "count": len(items), "items": items}

        return await _run_store_op(_work)

    async def add_watch_item(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body

        def _work() -> dict[str, Any]:
            mod, store = stores.shopping()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-shopping"}
            item = store.add_watch_item(
                name=str(body.get("name") or ""),
                merchant=str(body.get("merchant") or ""),
                target_price_cents=int(body.get("target_price_cents") or 0),
                url=str(body.get("url") or ""),
                sku=str(body.get("sku") or ""),
                currency=str(body.get("currency") or "USD"),
                notes=str(body.get("notes") or ""),
            )
            return {"ok": True, "advisory_only": True, "auto_purchase_enabled": AUTO_PURCHASE, "item": item.to_dict()}

        return await _run_store_op(_work, success_status=201)

    async def add_snapshot(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        item_id = request.match_info["item_id"]

        def _work() -> dict[str, Any]:
            mod, store = stores.shopping()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-shopping"}
            snap = store.record_price_snapshot(
                item_id=item_id,
                price_cents=int(body.get("price_cents") or 0),
                in_stock=bool(body.get("in_stock", True)),
                source=str(body.get("source") or "api"),
                notes=str(body.get("notes") or ""),
            )
            stats = mod.ShoppingMonitor(store).price_history_stats(item_id)
            return {"ok": True, "advisory_only": True, "auto_purchase_enabled": AUTO_PURCHASE, "snapshot": snap.to_dict(), "stats": stats.to_dict()}

        return await _run_store_op(_work, success_status=201)

    async def alerts(request: web.Request) -> web.Response:
        if (denied := _require_owner(request)) is not None:
            return denied
        as_of = (request.query.get("as_of") or "").strip() or None

        def _work() -> dict[str, Any]:
            mod, store = stores.shopping()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-shopping"}
            digest = mod.ShoppingMonitor(store).advisory_digest(as_of=as_of)
            digest["auto_purchase_enabled"] = AUTO_PURCHASE and bool(mod.AUTO_PURCHASE_ENABLED)
            return {"ok": True, **digest}

        return await _run_store_op(_work)

    app.router.add_get("/v1/life/shopping/watchlist", list_watchlist)
    app.router.add_post("/v1/life/shopping/watchlist", add_watch_item)
    app.router.add_post("/v1/life/shopping/watchlist/{item_id}/snapshots", add_snapshot)
    app.router.add_get("/v1/life/shopping/alerts", alerts)
    app.router.add_post(
        "/v1/life/shopping/purchase",
        _forbid_auto("auto_purchase_enabled", "auto_purchase_forbidden", "Autonomous purchasing is strictly forbidden (AUTO_PURCHASE=False)."),
    )


def _register_travel_routes(app: web.Application, stores: _LifeStores) -> None:
    async def list_trips(request: web.Request) -> web.Response:
        if (denied := _require_owner(request)) is not None:
            return denied
        status = (request.query.get("status") or "").strip() or None

        def _work() -> dict[str, Any]:
            mod, store = stores.travel()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-travel"}
            trips = [t.to_dict() for t in store.list_trips(status=status)]
            return {"ok": True, "advisory_only": True, "auto_booking_enabled": AUTO_BOOKING, "count": len(trips), "trips": trips}

        return await _run_store_op(_work)

    async def create_trip(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body

        def _work() -> dict[str, Any]:
            mod, store = stores.travel()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-travel"}
            trip = store.create_trip(
                name=str(body.get("name") or ""),
                destination=str(body.get("destination") or ""),
                start_date=str(body.get("start_date") or ""),
                end_date=str(body.get("end_date") or ""),
                home_timezone=str(body.get("home_timezone") or "UTC"),
                notes=str(body.get("notes") or ""),
            )
            return {"ok": True, "advisory_only": True, "auto_booking_enabled": AUTO_BOOKING, "trip": trip.to_dict()}

        return await _run_store_op(_work, success_status=201)

    async def trip_brief(request: web.Request) -> web.Response:
        if (denied := _require_owner(request)) is not None:
            return denied
        trip_id = request.match_info["trip_id"]
        disp_tz = (request.query.get("display_timezone") or "").strip() or None

        def _work() -> dict[str, Any]:
            mod, store = stores.travel()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-travel"}
            brief = mod.TravelPlanner(store).trip_brief(trip_id, display_timezone=disp_tz)
            brief["auto_booking_enabled"] = AUTO_BOOKING and bool(mod.AUTO_BOOKING_ENABLED)
            return {"ok": True, **brief}

        return await _run_store_op(_work)

    async def add_segment(request: web.Request) -> web.Response:
        if (denied := _require_owner(request, local_only=True)) is not None:
            return denied
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        trip_id = request.match_info["trip_id"]

        def _work() -> dict[str, Any]:
            mod, store = stores.travel()
            if mod is None or store is None:
                return {"_not_installed": "jaeger-travel"}
            seg = store.add_segment(
                trip_id=trip_id,
                segment_type=str(body.get("segment_type") or ""),
                title=str(body.get("title") or ""),
                start_at=str(body.get("start_at") or ""),
                start_tz=str(body.get("start_tz") or "UTC"),
                end_at=str(body.get("end_at") or ""),
                end_tz=str(body["end_tz"]).strip() if body.get("end_tz") else None,
                provider=str(body.get("provider") or ""),
                confirmation_code=str(body.get("confirmation_code") or ""),
                origin=str(body.get("origin") or ""),
                destination=str(body.get("destination") or ""),
                location=str(body.get("location") or ""),
                notes=str(body.get("notes") or ""),
            )
            return {"ok": True, "advisory_only": True, "auto_booking_enabled": AUTO_BOOKING, "segment": seg.to_dict()}

        return await _run_store_op(_work, success_status=201)

    app.router.add_get("/v1/life/travel/trips", list_trips)
    app.router.add_post("/v1/life/travel/trips", create_trip)
    app.router.add_get("/v1/life/travel/trips/{trip_id}/brief", trip_brief)
    app.router.add_post("/v1/life/travel/trips/{trip_id}/segments", add_segment)
    app.router.add_post(
        "/v1/life/travel/book",
        _forbid_auto("auto_booking_enabled", "auto_booking_forbidden", "Autonomous travel booking is strictly forbidden (AUTO_BOOKING=False)."),
    )


def register_personal_life_routes(
    app: web.Application,
    *,
    state_dir: Path | str | None = None,
    finance_store: Any = None,
    shopping_store: Any = None,
    travel_store: Any = None,
) -> None:
    """Mount `/v1/life/finance/*`, `/v1/life/shopping/*`, and `/v1/life/travel/*` onto an aiohttp app."""
    stores = _LifeStores(
        state_dir=state_dir,
        finance_store=finance_store,
        shopping_store=shopping_store,
        travel_store=travel_store,
    )
    _register_finance_routes(app, stores)
    _register_shopping_routes(app, stores)
    _register_travel_routes(app, stores)


__all__ = ["AUTO_BOOKING", "AUTO_PURCHASE", "AUTO_SPEND", "NO_STORE", "register_personal_life_routes"]
