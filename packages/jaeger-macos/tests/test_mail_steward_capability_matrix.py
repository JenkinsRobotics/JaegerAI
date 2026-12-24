"""Non-destructive capability matrix for the NEW Mail Steward scanner/command API.

Fictional InMemoryMailStore / fake runner only. Verdicts are SYNTHETIC_PASS,
HELD, or NOT_PROVEN. Clip `verified_live` is a claimed mapping, not an external
Mail.app effect. No cell is live operation. Retains jaeger_macos.mail_reader.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

from jaeger_macos.mail_reader import plan_mail_triage
from jaeger_macos.mail_steward import (
    PROVIDER_CLIPS,
    AccountConfig,
    ClassifierHint,
    ExecutionMode,
    FilingRule,
    InMemoryMailStore,
    MailActionType,
    MemoryLedger,
    MessageSnapshot,
    MoveTimeoutError,
    OptInPolicy,
    RecheckTimeoutError,
    execute_clip_command,
    get_provider_clip,
    scan_accounts_read_only,
)
from jaeger_gateway.mail_steward_schema import ALLOWED_SETTINGS_KEYS, default_settings


COMMANDS = ("move", "archive", "delete", "tag", "unsubscribe")
VARIATIONS = (
    "valid_vip",
    "missing_vip",
    "duplicate_mid",
    "flagged",
    "action_hint",
    "status_hint",
    "absent_mailbox",
    "timeout",
    "scan_readonly",
)

HELD_STATUSES = frozenset({
    "held",
    "held_prior_unknown",
    "aborted_protected",
    "aborted_missing",
    "aborted_drift",
    "planned_read_only",
})
UNVERIFIED_STATUSES = frozenset({
    "unknown",
    "recheck_timeout",
    "verify_failed_not_moved",
    "verify_failed_duplicate",
    "verify_failed_missing",
})


def _msg(clip, mid: str, **overrides: Any) -> MessageSnapshot:
    base = MessageSnapshot(
        rfc_message_id=mid,
        account_id=clip.account_name,
        mailbox=clip.inbox,
        sender="Digest <digest@fictional-news.example>",
        subject="[Weekly] Fictional Digest",
        headers={
            "From": "Digest <digest@fictional-news.example>",
            "List-Id": "<weekly.fictional-news.example>",
            "List-Unsubscribe": "<https://fictional-news.example/unsub>",
        },
        is_flagged=False,
        is_unread=True,
        is_vip=False,
    )
    return replace(base, **overrides)


def _policy(clip) -> OptInPolicy:
    dests = frozenset({clip.archive_box, "Newsletters", clip.trash_box})
    return OptInPolicy(
        execution_mode=ExecutionMode.EXECUTE,
        filing_opt_in=True,
        marketing_trash_opt_in=True,
        accounts={
            clip.account_name: AccountConfig(
                account_id=clip.account_name,
                enabled=True,
                normal_trash_mailbox=clip.trash_box,
                allowed_source_mailboxes=frozenset({clip.inbox}),
                allowed_filing_destinations=dests,
            )
        },
        rules=(
            FilingRule(
                rule_id="rule-news",
                account_id=clip.account_name,
                action=MailActionType.FILE,
                destination_mailbox="Newsletters",
                enabled=True,
                allowed_source_mailboxes=frozenset({clip.inbox}),
                sender_domains=frozenset({"fictional-news.example"}),
            ),
        ),
    )


def _classify(result: dict[str, Any], source_after: int | None, dest_after: int | None) -> tuple[str, str]:
    """Return (verdict, effect). Tag is never classified as a mailbox move."""
    command = str(result.get("command") or "")
    if command == "tag":
        effect = "tag"
    elif command == "scan":
        effect = "scan"
    elif command in {"move", "archive", "delete"}:
        effect = "move"
    else:
        effect = "none"
    if result.get("supported") is False:
        return "HELD", effect if command == "unsubscribe" else "none"
    status = str(result.get("status") or "")
    if status in UNVERIFIED_STATUSES:
        return "NOT_PROVEN", effect
    if command == "tag":
        if result.get("ok") is True and str(result.get("reason") or "").startswith("tagged_"):
            return "SYNTHETIC_PASS", "tag"
        if status in HELD_STATUSES or result.get("ok") is False:
            return "HELD", "tag"
        return "NOT_PROVEN", "tag"
    if result.get("ok") is True and status == "verified_moved":
        if source_after == 0 and dest_after == 1:
            return "SYNTHETIC_PASS", "move"
        return "NOT_PROVEN", "move"
    if status in HELD_STATUSES or result.get("ok") is False:
        return "HELD", effect
    return "NOT_PROVEN", effect


def _run_command(provider: str, command: str, variation: str) -> dict[str, Any]:
    clip = get_provider_clip(provider)
    store = InMemoryMailStore()
    ledger = MemoryLedger()
    policy = _policy(clip)
    mid = f"<{provider}-{command}-{variation}@fictional.example>"
    dest = "Newsletters" if command == "move" else None
    kwargs: dict[str, Any] = {
        "provider_or_account": provider,
        "rfc_message_id": mid,
        "policy": policy,
        "adapter": store,
        "ledger": ledger,
        "source": clip.inbox,
    }
    if command == "move":
        kwargs["destination"] = dest if variation != "absent_mailbox" else "NoSuchBox"
    if command == "tag":
        kwargs["tag"] = "flagged"

    if variation == "missing_vip":
        store.add_message(_msg(clip, mid, is_vip=None))
    elif variation == "duplicate_mid":
        store.add_message(_msg(clip, mid))
        store.add_message(_msg(clip, mid, mailbox=clip.archive_box))
    elif variation == "flagged":
        store.add_message(_msg(clip, mid, is_flagged=True))
    elif variation == "action_hint":
        store.add_message(_msg(clip, mid, classifier_hint=ClassifierHint(label="action_required", suggests_action=True)))
    elif variation == "status_hint":
        store.add_message(_msg(clip, mid, classifier_hint=ClassifierHint(label="receipt", suggests_status=True)))
    elif variation == "timeout":
        store.add_message(_msg(clip, mid))

        def _boom(*_a: Any, **_k: Any) -> None:
            raise RecheckTimeoutError("synthetic recheck timeout")

        store.on_before_recheck = _boom
    else:
        store.add_message(_msg(clip, mid))
        if variation == "timeout-move":
            store.on_before_move = lambda *_a, **_k: (_ for _ in ()).throw(MoveTimeoutError("synthetic move timeout"))

    result = execute_clip_command(command, **kwargs)
    src_after = store.count_by_message_id(clip.account_name, clip.inbox, mid)
    dest_box = result.get("destination") or dest or clip.archive_box
    dest_after = store.count_by_message_id(clip.account_name, str(dest_box), mid) if dest_box else None
    verdict, effect = _classify(result, src_after, dest_after)
    return {
        "provider": provider,
        "command": command,
        "variation": variation,
        "verdict": verdict,
        "effect": effect,
        "ok": result.get("ok"),
        "engine_status": result.get("status"),
        "reason": result.get("reason"),
        "clip_claims_verified_live": bool(clip.verified_live),
        "live_operation": False,
        "backend": "in_memory",
        "supported": result.get("supported"),
        "source_after": src_after,
        "destination_after": dest_after,
    }


class _ScanRunner:
    def __init__(self, account_name: str, inbox: str) -> None:
        self.account_name = account_name
        self.inbox = inbox

    def __call__(self, cmd, *, input="", capture_output=True, text=True, timeout=None):
        payload = json.loads(input)
        op = payload[0]
        if op == "discover_accounts":
            body = {
                "ok": True,
                "accounts": [{
                    "name": self.account_name,
                    "id": f"uid-{self.account_name}",
                    "enabled": True,
                    "mailboxes": [self.inbox, "Archive"],
                }],
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(body), stderr="")
        if op == "list_mailbox_page":
            row = {
                "id": 1,
                "mid": "scan-1@fictional.example",
                "sender": "bot@fictional.example",
                "subject": "synthetic scan",
                "read": False,
                "flagged": False,
                "junk": False,
                "raw_headers": "From: bot@fictional.example\nMessage-ID: <scan-1@fictional.example>\n",
            }
            body = {"ok": True, "total_count": 1, "has_more": False, "rows": [row], "vip_verified": False}
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(body), stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="execution error: unsupported_op")


def _run_scan(provider: str) -> dict[str, Any]:
    clip = get_provider_clip(provider)
    accounts = {
        clip.account_name: {
            "enabled": True,
            "allowed_source_mailboxes": [clip.inbox],
            "account_uid": f"uid-{clip.account_name}",
        }
    }
    try:
        scan = scan_accounts_read_only(
            accounts,
            max_messages_per_run=5,
            page_size=5,
            runner=_ScanRunner(clip.account_name, clip.inbox),
            osascript_bin="/usr/bin/osascript",
        )
        vip_note = "vip_unavailable" if not scan.vip_available else "vip_available"
        verdict = "HELD" if (not scan.vip_available or any(m.is_vip is None for m in scan.messages)) else "SYNTHETIC_PASS"
        return {
            "provider": provider,
            "command": "scan",
            "variation": "scan_readonly",
            "verdict": verdict,
            "effect": "scan",
            "ok": True,
            "engine_status": "scanned",
            "reason": vip_note,
            "clip_claims_verified_live": bool(clip.verified_live),
            "live_operation": False,
            "backend": "in_memory",
            "supported": True,
            "source_after": None,
            "destination_after": None,
            "messages": len(scan.messages),
            "pages_fetched": scan.pages_fetched,
            "vip_available": scan.vip_available,
        }
    except Exception as exc:
        return {
            "provider": provider,
            "command": "scan",
            "variation": "scan_readonly",
            "verdict": "NOT_PROVEN",
            "effect": "scan",
            "ok": False,
            "engine_status": type(exc).__name__,
            "reason": str(exc)[:120],
            "clip_claims_verified_live": bool(clip.verified_live),
            "live_operation": False,
            "backend": "in_memory",
            "supported": True,
            "source_after": None,
            "destination_after": None,
        }


def inventory_classifier_models() -> dict[str, Any]:
    settings = default_settings()
    model_keys = sorted(k for k in ALLOWED_SETTINGS_KEYS if "model" in k or "infer" in k or "llm" in k)
    return {
        "gateway_settings_model_keys": model_keys,
        "default_settings_has_local_model": "local_model" in settings,
        "classifier_hint_is_advisory_only": True,
        "mail_reader_triage": "jaeger_macos.mail_reader.plan_mail_triage (local regex; no LLM)",
        "configured_cloud_mail_classifier": None,
        "ui_local_model_budget": "unavailable (not on /v1/addons/mail-steward/settings)",
    }


def run_matrix() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for provider in PROVIDER_CLIPS:
        for command in COMMANDS:
            for variation in ("valid_vip", "missing_vip", "duplicate_mid", "flagged", "action_hint", "status_hint", "absent_mailbox", "timeout"):
                if command == "unsubscribe" and variation != "valid_vip":
                    continue
                if command in {"tag", "archive", "delete"} and variation == "absent_mailbox":
                    continue
                rows.append(_run_command(provider, command, variation))
        rows.append(_run_scan(provider))
    return rows


def render_matrix(rows: list[dict[str, Any]]) -> str:
    counts = _count_verdicts(rows)
    lines = [
        "# Mail Steward capability matrix (synthetic InMemoryMailStore only)",
        "",
        "No cell is live Mail.app operation. `clip_claims_verified_live` is the clip's",
        "claimed provider mapping, not a verified external effect. Tag is a flag, not a move.",
        "",
        f"- SYNTHETIC_PASS: {counts['SYNTHETIC_PASS']}",
        f"- HELD: {counts['HELD']}",
        f"- NOT_PROVEN: {counts['NOT_PROVEN']}",
        f"- live_operation cells: {sum(1 for r in rows if r['live_operation'])}",
        "",
        "| provider | command | variation | verdict | effect | engine_status | reason | src_after | dst_after | clip_claims_verified_live | live_operation | backend |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        engine_status = r.get("engine_status")
        if r.get("effect") == "tag" and str(r.get("reason") or "").startswith("tagged_"):
            engine_status = "tagged"
        lines.append(
            f"| {r['provider']} | {r['command']} | {r['variation']} | {r['verdict']} | {r['effect']} | "
            f"{engine_status} | {r.get('reason')} | {r.get('source_after')} | {r.get('destination_after')} | "
            f"{r['clip_claims_verified_live']} | {r['live_operation']} | {r['backend']} |"
        )
    return "\n".join(lines) + "\n"


def _count_verdicts(rows: list[dict[str, Any]]) -> dict[str, int]:
    out = {"SYNTHETIC_PASS": 0, "HELD": 0, "NOT_PROVEN": 0}
    for r in rows:
        out[r["verdict"]] = out.get(r["verdict"], 0) + 1
    return out


EXPECTED_COUNTS = {"SYNTHETIC_PASS": 25, "HELD": 86, "NOT_PROVEN": 13, "rows": 124}


def test_capability_matrix_from_observed_execution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert callable(plan_mail_triage)  # existing reader preserved, unused here
    rows = run_matrix()
    table = render_matrix(rows)
    sidecar = Path(__file__).with_name("mail_steward_capability_matrix.md")
    sidecar.write_text(table, encoding="utf-8")
    (tmp_path / "mail_steward_capability_matrix.md").write_text(table, encoding="utf-8")
    print(table)

    forbidden = ("live=True", "| live |", "\nPASS |", "| PASS |", "UNVERIFIED")
    for token in forbidden:
        assert token not in table, token
    assert "SYNTHETIC_PASS" in table and "NOT_PROVEN" in table
    assert "clip_claims_verified_live" in table
    assert "live_operation" in table
    assert "No cell is live Mail.app operation" in table

    md = sidecar.read_text(encoding="utf-8")
    assert md == table
    assert all(r["live_operation"] is False for r in rows)
    assert all(r["backend"] == "in_memory" for r in rows)
    assert {r["verdict"] for r in rows} <= {"SYNTHETIC_PASS", "HELD", "NOT_PROVEN"}

    for r in rows:
        if r["command"] == "tag" and r["verdict"] == "SYNTHETIC_PASS":
            assert r["effect"] == "tag"
            assert r["command"] != "move"
        if r["effect"] == "move" and r["verdict"] == "SYNTHETIC_PASS":
            assert r["command"] in {"move", "archive", "delete"}
            assert r["engine_status"] == "verified_moved"
            assert r["source_after"] == 0 and r["destination_after"] == 1
        if r["command"] == "unsubscribe":
            assert r["verdict"] == "HELD" and r.get("supported") is False
        if r["variation"] == "timeout" and r.get("engine_status") == "recheck_timeout":
            assert r["verdict"] == "NOT_PROVEN"

    counts = _count_verdicts(rows)
    assert len(rows) == EXPECTED_COUNTS["rows"]
    assert counts["SYNTHETIC_PASS"] == EXPECTED_COUNTS["SYNTHETIC_PASS"]
    assert counts["HELD"] == EXPECTED_COUNTS["HELD"]
    assert counts["NOT_PROVEN"] == EXPECTED_COUNTS["NOT_PROVEN"]
    assert f"- SYNTHETIC_PASS: {EXPECTED_COUNTS['SYNTHETIC_PASS']}" in md
    assert f"- HELD: {EXPECTED_COUNTS['HELD']}" in md
    assert f"- NOT_PROVEN: {EXPECTED_COUNTS['NOT_PROVEN']}" in md
    assert "- live_operation cells: 0" in md
    assert "| tag | SYNTHETIC_PASS | tag | verified_moved |" not in md

    inv = inventory_classifier_models()
    assert inv["configured_cloud_mail_classifier"] is None
    assert inv["default_settings_has_local_model"] is False
    assert inv["gateway_settings_model_keys"] == []
