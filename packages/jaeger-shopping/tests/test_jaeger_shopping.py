"""Comprehensive tests for jaeger-shopping (SQLite WAL watchlist, monitor, order deadlines, fail-closed)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from jaeger_shopping import (
    AUTO_PURCHASE_ENABLED,
    AutoPurchaseForbiddenError,
    ShoppingMonitor,
    ShoppingStore,
)


def test_wal_mode_and_watchlist_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "shopping.db"
    with ShoppingStore(db_file) as store:
        assert store.journal_mode == "wal"
        item = store.add_watch_item(
            "Studio Monitor Headphones",
            "AudioShop",
            target_price_cents=18_000,
            sku="HD-500",
        )
        store.record_price_snapshot(item.item_id, 22_000, observed_at="2026-05-01T10:00:00Z")
        store.record_price_snapshot(item.item_id, 17_500, observed_at="2026-05-05T10:00:00Z")

    with ShoppingStore(db_file) as reopened:
        items = reopened.list_watch_items()
        assert len(items) == 1
        snaps = reopened.list_price_snapshots(items[0].item_id)
        assert [s.price_cents for s in snaps] == [22_000, 17_500]


def test_fail_closed_no_auto_purchase(tmp_path: Path) -> None:
    assert AUTO_PURCHASE_ENABLED is False
    with ShoppingStore(tmp_path / "fail_closed.db") as store:
        item = store.add_watch_item("Mechanical Keyboard", "KeyStore", target_price_cents=12_000)
        rec = store.create_purchase_recommendation(item.item_id, 11_500, "Below target price")
        assert rec.status == "advisory_pending_owner"

        with pytest.raises(AutoPurchaseForbiddenError):
            store.execute_auto_purchase(item.item_id, max_price_cents=12_000)


def test_price_drop_alerts_and_history_stats(tmp_path: Path) -> None:
    with ShoppingStore(tmp_path / "monitor.db") as store:
        # Item 1: drops below target AND all-time low AND significant drop
        item1 = store.add_watch_item("4K Display", "TechMart", target_price_cents=40_000)
        store.record_price_snapshot(item1.item_id, 50_000, observed_at="2026-05-01T09:00:00Z")
        store.record_price_snapshot(item1.item_id, 46_000, observed_at="2026-05-03T09:00:00Z")
        store.record_price_snapshot(item1.item_id, 38_000, observed_at="2026-05-06T09:00:00Z")

        # Item 2: below target, but OUT OF STOCK -> skipped when require_in_stock=True
        item2 = store.add_watch_item("Portable SSD", "TechMart", target_price_cents=10_000)
        store.record_price_snapshot(item2.item_id, 9_000, observed_at="2026-05-06T09:00:00Z", in_stock=False)

        # Item 3: rising price above target -> no alert
        item3 = store.add_watch_item("USB-C Hub", "OfficeSupply", target_price_cents=4_000)
        store.record_price_snapshot(item3.item_id, 5_000, observed_at="2026-05-01T09:00:00Z")
        store.record_price_snapshot(item3.item_id, 5_500, observed_at="2026-05-06T09:00:00Z")

        monitor = ShoppingMonitor(store)
        alerts = monitor.check_price_drops()
        assert len(alerts) == 1
        a = alerts[0]
        assert a.item_id == item1.item_id
        assert set(a.alert_types) == {"target_reached", "all_time_low", "significant_drop"}
        assert a.savings_vs_target_cents == 2_000
        assert a.advisory_only is True

        # Including out-of-stock picks up item 2
        all_alerts = monitor.check_price_drops(require_in_stock=False)
        assert {x.item_id for x in all_alerts} == {item1.item_id, item2.item_id}

        stats1 = monitor.price_history_stats(item1.item_id)
        assert stats1.trend == "falling"
        assert stats1.min_price_cents == 38_000
        assert stats1.max_price_cents == 50_000
        assert stats1.at_or_below_target is True

        stats3 = monitor.price_history_stats(item3.item_id)
        assert stats3.trend == "rising"
        assert stats3.at_or_below_target is False


def test_order_return_deadlines_and_warranty_alerts(tmp_path: Path) -> None:
    with ShoppingStore(tmp_path / "orders.db") as store:
        # Delivered May 1 with 30-day return window -> return deadline May 31; 12m warranty -> 2027-04-28
        ord1 = store.record_order(
            "TechMart",
            "Standing Desk",
            total_cents=65_000,
            purchased_at="2026-04-28",
            delivered_at="2026-05-01",
            return_window_days=30,
            warranty_months=12,
            status="delivered",
            order_number="ORD-1001",
        )
        assert ord1.return_deadline == "2026-05-31"
        assert ord1.warranty_expires_at == "2027-04-28"

        # Older order whose warranty expires soon (purchased 2025-06-05, 12m warranty -> 2026-06-05)
        ord2 = store.record_order(
            "AudioShop",
            "Studio Mic",
            total_cents=25_000,
            purchased_at="2025-06-05",
            return_window_days=14,
            warranty_months=12,
            status="delivered",
            order_number="ORD-0990",
        )
        assert ord2.warranty_expires_at == "2026-06-05"

        # Returned order should be ignored by deadline alerts
        store.record_order(
            "TechMart",
            "Mousepad",
            total_cents=2_500,
            purchased_at="2026-05-20",
            return_window_days=10,
            warranty_months=12,
            status="returned",
        )

        # Updating delivery date recalculates return deadline cleanly
        ord3 = store.record_order(
            "GearCo",
            "Travel Backpack",
            total_cents=18_000,
            purchased_at="2026-05-10",
            return_window_days=15,
            warranty_months=24,
            status="shipped",
        )
        ord3_deliv = store.update_order_status(ord3.order_id, "delivered", delivered_at="2026-05-18")
        assert ord3_deliv.return_deadline == "2026-06-02"

        monitor = ShoppingMonitor(store)
        ret_alerts = monitor.return_deadline_alerts(as_of="2026-05-29", horizon_days=10)
        assert [a.order_id for a in ret_alerts] == [ord1.order_id, ord3.order_id]
        assert ret_alerts[0].severity == "urgent"
        assert ret_alerts[0].days_remaining == 2
        assert ret_alerts[1].severity == "upcoming"

        war_alerts = monitor.warranty_alerts(as_of="2026-05-29", horizon_days=14)
        assert len(war_alerts) == 1
        assert war_alerts[0].order_id == ord2.order_id
        assert war_alerts[0].severity == "urgent"

        digest = monitor.advisory_digest(as_of="2026-05-29")
        assert digest["advisory_only"] is True
        assert digest["auto_purchase_enabled"] is False
        assert len(digest["return_deadlines"]) == 2
        assert len(digest["warranty_alerts"]) == 1


def test_package_layering_isolation() -> None:
    forbidden = {"jaeger_ai", "jaeger_agent", "jaeger_os", "jaeger_gateway"}
    src_root = Path(__file__).resolve().parents[1] / "src"
    for py_file in sorted(src_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.split(".")[0])
        assert not (imported & forbidden), f"{py_file} has forbidden imports: {imported & forbidden}"
