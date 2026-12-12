"""Exercise clean profiles, interrupted migration and rollback in disposable homes.

Requires the development dependencies and the pinned prior revision in local Git.
--drafts additionally checks browser storage using Bun and Playwright Chromium.
No provider, external service, installed UI or existing profile is needed.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "dev/tests/profile_upgrade_worker.py"
BASELINES = {
    "workbench": "294a19f32ffad34437bbbd724027b1c651c7ff01",
    "master": "3f243b8fb2d38dadd35002c346c5946d80705d70",
}
STASH = "frontend/web/apps/desktop/src/store/composer-draft-stash.ts"


def previous_source(folder: Path, baseline: str):
    # The archive contains the actual prior runtime, schemas and client storage codec.
    paths = [":(glob)packages/jaeger-*/src/**"]
    if baseline == "workbench":
        paths.append(STASH)
    data = subprocess.check_output(
        ["git", "archive", BASELINES[baseline], "--", *paths],
        cwd=ROOT,
        timeout=30,
    )
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(folder, filter="data")


def disposable(root: Path) -> str:
    for directory in ("home", "project", "tmp"):
        (root / directory).mkdir(parents=True, mode=0o700)
    marker = "fixture" + secrets.token_hex(8)
    (root / ".disposable").write_text(marker)
    return marker


def runtime(root: Path, code: Path, mode: str):
    env = {
        "HOME": str(root / "home"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "en_US.UTF-8",
        "PATH": os.defpath,
        "FIXTURE_PACKAGES": str(code / "packages"),
        "JAEGER_DISABLE_ALL_OPTIONAL_WORKERS": "1",
        "JAEGER_DISABLE_EMBODIMENT": "1",
        "JAEGER_DISABLE_INTEGRATIONS": "1",
    }
    marker = (root / ".disposable").read_text()
    result = subprocess.run(
        [sys.executable, "-IB", str(WORKER), mode, marker],
        cwd=root / "project",
        env=env,
        timeout=60,
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    if mode == "interrupt":
        assert result.returncode == 86, (
            f"Missed interruption boundary, status {result.returncode}"
        )
        return None
    result.check_returncode()
    return json.loads(result.stdout.splitlines()[-1])


def evidence(root: Path, *, migrated=False, crashed=False):
    path = root / "home/.jaeger/modular_gateway.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        assert conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        columns = [r[1] for r in conn.execute("PRAGMA table_info(requests)")]
        assert ("journal_eligible" in columns) == migrated
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert ("awake_state" in tables) == (migrated or crashed)
        history = conn.execute(
            "SELECT * FROM messages WHERE session_id='sess_profile_history' ORDER BY id"
        ).fetchall()
        assert len(history) == 104
        statuses = dict(conn.execute("SELECT request_id, status FROM requests"))
        if migrated:
            assert "admitted_prompt" in columns
            assert conn.execute(
                "SELECT status, execution_generation FROM approvals"
            ).fetchall() == [("pending", 1)]
            assert conn.execute(
                "SELECT count(*) FROM requests WHERE request_id != 'req_fixture_after' AND journal_eligible"
            ).fetchone() == (0,)
            assert statuses == {
                "req_fixture_running": "failed",
                "req_fixture_queued": "interrupted",
                "req_fixture_after": "completed",
            }
        else:
            assert statuses == {
                "req_fixture_running": "running",
                "req_fixture_queued": "queued",
            }
        return history


def hashes(root: Path) -> dict[str, str]:
    out = {}
    for entry in root.rglob("*"):
        assert not entry.is_symlink()
        if entry.is_file():
            out[str(entry.relative_to(root))] = hashlib.sha256(
                entry.read_bytes()
            ).hexdigest()
    return out


def check_separation(profile: Path, other: str):
    for entry in profile.rglob("*"):
        if entry.is_file():
            assert other.encode() not in entry.read_bytes(), (
                f"Other profile marker in {entry.name}"
            )


def draft_bundle(source: Path, temp: Path):
    temp.mkdir()
    shutil.copyfile(source / STASH, temp / "stash.ts")
    (temp / "draft.ts").write_text(
        "import * as store from './stash'; window.drafts = store;"
    )
    subprocess.run(
        ["bun", "build", "--target=browser", "draft.ts", "--outfile", "draft.js"],
        cwd=temp,
        timeout=30,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return temp / "draft.js"


def drafts(
    browser, root: Path, bundle: Path, *, expect: str | None, save: str | None = None
):
    # Both contexts use the same origin. Only the profile's storage state differs.
    path = root / "home/browser-state.json"
    context = browser.new_context(storage_state=str(path) if path.is_file() else None)
    try:
        context.route(
            "**/*",
            lambda route: route.fulfill(content_type="text/html", body="<body></body>"),
        )
        page = context.new_page()
        page.goto("https://profile-test.invalid/")
        page.add_script_tag(path=str(bundle))
        read = "() => window.drafts.readDraftStash().get('sess_profile_history')?.text ?? null"
        assert page.evaluate(read) == expect
        if save:
            assert page.evaluate(
                """text => window.drafts.writeDraftStash(
                new Map([['sess_profile_history', {at: Date.now(), text}]]),
                'hermes:composer-drafts:v3'
            )""",
                save,
            )
            assert page.evaluate(read) == save
            context.storage_state(path=str(path))
    finally:
        context.close()


def rehearse(base: Path, candidate: Path, baseline: str, browser=None):
    old, first, second = base / "previous", base / "first", base / "second"
    backup, preserved = base / "backup", base / "after-upgrade"
    previous_source(old, baseline)
    marker1, marker2 = disposable(first), disposable(second)
    blank = runtime(first, old, "seed-prior")
    initial = evidence(first)
    assert runtime(second, candidate, "empty") == blank
    check_separation(second, marker1)
    assert runtime(second, candidate, "seed-other") == blank
    if browser:
        before = draft_bundle(old, base / "old-browser")
        current = draft_bundle(candidate, base / "current-browser")
        drafts(browser, first, before, expect=None, save=marker1)
        drafts(browser, second, current, expect=None, save=marker2)
    # Both workers have exited. Copy the whole tree, including browser data, project and sidecars.
    shutil.copytree(first, backup)
    fingerprint = hashes(backup)
    assert hashes(first) == fingerprint
    runtime(first, candidate, "interrupt")
    assert evidence(first, crashed=True) == initial
    upgraded = runtime(first, candidate, "upgrade")
    assert evidence(first, migrated=True) == initial
    assert runtime(first, candidate, "restart") == upgraded
    assert evidence(first, migrated=True) == initial
    kept = hashes(first)
    for file in (
        "identity.json",
        "secrets.env",
        "cloud_models.json",
        "model_routing.json",
        "permission_rules.json",
        "authorized_grants.json",
    ):
        key = "home/.jaeger/" + file
        assert kept[key] == fingerprint[key], f"Changed profile data in {file}"
    runtime(second, candidate, "verify-second")
    check_separation(first, marker2)
    check_separation(second, marker1)
    if browser:
        drafts(browser, first, current, expect=marker1, save=marker1 + "-edited")
        drafts(browser, second, current, expect=marker2)
    # Never open a migrated database in older code. Preserve all new work separately.
    first.rename(preserved)
    shutil.copytree(backup, first)
    assert hashes(first) == fingerprint == hashes(backup)
    assert evidence(first) == initial
    runtime(first, old, "rollback")
    assert evidence(preserved, migrated=True) == initial
    if browser:
        drafts(browser, first, before, expect=marker1)
        drafts(browser, preserved, current, expect=marker1 + "-edited")
    return {
        "prior": BASELINES[baseline],
        "homes": 2,
        "messages": len(initial),
        "interruption": "recovered",
        "restart": "same first wake, journal, settings and one handoff",
        "rollback": "verified before old startup",
        "browser_drafts": "verified" if browser else "not run",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate", type=Path, default=ROOT, help="Local checkout to verify"
    )
    parser.add_argument(
        "--drafts", action="store_true", help="Include real Chromium localStorage"
    )
    parser.add_argument("--baseline", choices=BASELINES, default="workbench")
    args = parser.parse_args()
    if args.drafts and args.baseline != "workbench":
        parser.error("The pinned master snapshot predates the workbench draft store")
    if not __debug__:
        parser.error(
            "Run without Python optimization so verification assertions are enabled"
        )
    candidate = args.candidate.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="jaeger-upgrade-") as folder:
        root = Path(folder).resolve()
        if args.drafts:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as driver:
                browser = driver.chromium.launch(headless=True)
                try:
                    report = rehearse(root, candidate, args.baseline, browser)
                finally:
                    browser.close()
        else:
            report = rehearse(root, candidate, args.baseline)
        print(json.dumps(report))


if __name__ == "__main__":
    main()
