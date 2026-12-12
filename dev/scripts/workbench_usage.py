"""Test the installed Usage page against dated fixture rows in a new, empty Gateway ledger."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

# Age in days, model, provider, prompt tokens, completion tokens, latency ms and estimated USD.
ROWS = [
    (1, "fixture-a", "edge", 105, 12, 125, 0.125),
    (4, "fixture-a", "edge", 45, 8, 375, 0.000004),
    (11, "fixture-a", "hosted", 99, 42, 1500, 1.75),
    (44, "fixture-b", "private", 16, 8, 900, 0),
    (75, "fixture-b", "private", 11, 6, 500, 0.000001),
    (110, "expired", "edge", 19, 18, 600, 100),
]
EDGE = ("fixture-a", "edge", "2", "150", "20", "250 ms", "$0.125004")
HOSTED = ("fixture-a", "hosted", "1", "99", "42", "1.5 s", "$1.75")
PRIVATE = ("fixture-b", "private", "2", "27", "14", "700 ms", "$0.000001")


def verify_usage(page, disposable: Path, evidence):
    from playwright.sync_api import expect

    ledger = disposable / "home/.jaeger/model_telemetry.sqlite3"
    if not ledger.is_file() or not ledger.resolve().is_relative_to(
        disposable.resolve()
    ):
        raise RuntimeError("Usage fixture requires its own isolated ledger")
    calls = []
    pattern = "**/v1/models/telemetry?*"

    def capture(request):
        url = urlsplit(request.url)
        if url.path == "/v1/models/telemetry":
            calls.append(parse_qs(url.query))

    page.on("request", capture)
    page.get_by_role("button", name="Settings", exact=True).first.click()
    page.get_by_text("Usage", exact=True).first.click()
    empty = page.get_by_text("No model calls recorded in this period.", exact=True)
    expect(empty).to_be_visible(timeout=12000)
    expect(
        page.get_by_text(
            "Per-agent counts and billed amounts are unavailable.", exact=False
        )
    ).to_be_visible()
    refresh = page.get_by_role("button", name="Refresh", exact=True)
    table = page.locator(".usage-settings-panel table")
    if evidence:
        page.screenshot(path=str(evidence / "usage-empty.png"))
    with closing(sqlite3.connect(ledger)) as db:
        if db.execute("SELECT count(*) FROM model_usage_events").fetchone() != (0,):
            raise RuntimeError("Refusing to seed a populated usage ledger")
        with db:
            now = time.time()
            db.executemany(
                "INSERT INTO model_usage_events (created_at, model_id, provider, prompt_tokens, "
                "completion_tokens, latency_ms, estimated_cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(now - days * 86400, *rest) for days, *rest in ROWS],
            )

    def check(days, count, dollars, rows):
        expect(
            page.get_by_role("button", name=f"{days}d", exact=True)
        ).to_have_attribute("aria-pressed", "true")
        expect(table.locator("caption")).to_have_text(
            f"{count} model calls · Estimated total {dollars}", timeout=12000
        )
        actual = table.locator("tbody tr").evaluate_all(
            """rows => rows.map(row => [row.cells[0].firstChild.textContent, row.cells[0].lastChild.textContent,
            ...Array.from(row.cells).slice(1).map(cell => cell.textContent)])"""
        )
        if sorted(map(tuple, actual)) != sorted(rows):
            raise RuntimeError(f"Unexpected {days}-day totals: {actual}")
        if calls[-1] != {"live": ["0"], "window_days": [str(days)]}:
            raise RuntimeError(f"Incorrect usage window: {calls[-1]}")

    refresh.click()
    check(30, 3, "$1.875004", [EDGE, HOSTED])
    page.get_by_text("7d", exact=True).first.click()
    check(7, 2, "$0.125004", [EDGE])
    page.get_by_text("90d", exact=True).first.click()
    check(90, 5, "$1.875005", [EDGE, HOSTED, PRIVATE])
    if evidence:
        page.locator(".usage-settings-toolbar").evaluate(
            "e => Promise.all(e.getAnimations({subtree:true}).map(effect => effect.finished))"
        )
        page.screenshot(path=str(evidence / "usage-90.png"))

    def unavailable(route):
        route.fulfill(status=503, json={"error": "Ledger temporarily unavailable"})

    page.route(pattern, unavailable)
    try:
        refresh.click()
        expect(
            page.get_by_text("Could not load recorded usage.", exact=False)
        ).to_be_visible()
        expect(table).to_have_count(0)
        expect(empty).to_have_count(0)
        if evidence:
            page.screenshot(path=str(evidence / "usage-failure.png"))
    finally:
        page.unroute(pattern, unavailable)
    refresh.click()
    check(90, 5, "$1.875005", [EDGE, HOSTED, PRIVATE])
    page.remove_listener("request", capture)
    page.get_by_role("button", name="Chats", exact=True).first.click()
    expect(table).to_have_count(0)
    print(
        "Verified 7/30/90-day usage against 2/3/5 recorded calls, empty ledger, failure and recovery.",
        flush=True,
    )
