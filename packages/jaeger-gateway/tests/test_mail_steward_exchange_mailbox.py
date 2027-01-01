"""Exchange Inbox vs INBOX default, plus VIP default-path load (fictional only)."""
from __future__ import annotations

import json
import os
import plistlib
from pathlib import Path

from jaeger_gateway.mail_steward_service import MailStewardAddonService
from jaeger_macos.mail_steward import InMemoryMailStore, MessageSnapshot
from jaeger_macos.mail_steward.scanner import _load_vip_snapshot_fail_closed


def test_mail_list_exchange_inbox_alias_does_not_use_uppercase_inbox(tmp_path: Path) -> None:
    store = InMemoryMailStore()
    store.add_message(MessageSnapshot(
        rfc_message_id="<exch-list@fictional.example>",
        account_id="Exchange",
        mailbox="Inbox",
        sender="bot@fictional.example",
        subject="synthetic",
        is_vip=None,
    ))
    svc = MailStewardAddonService(tmp_path / "state")
    svc.set_synthetic_runtime(message_fetcher=lambda _s: [], adapter=store)
    listed = svc.list_messages(account="Exchange", mailbox="INBOX", limit=3)
    assert listed["ok"] is True
    assert listed["count"] == 1
    assert listed["mailbox"] == "Inbox"
    assert listed["messages"][0]["account"] == "Exchange"
    missing = store.list_mailbox("Exchange", "INBOX")
    assert missing == []


def test_empty_vip_path_uses_default_home_plist_without_reading_live_mail(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    mail = home / "Library" / "Mail"
    data = mail / "V10" / "MailData"
    data.mkdir(parents=True)
    os.chmod(mail, 0o700)
    plist = data / "VIPs.plist"
    payload = {"vip-1": {"Name": "Fictional", "EmailAddresses": ["vip@fictional.example"]}}
    with open(plist, "wb") as fh:
        plistlib.dump(payload, fh)
    os.chmod(plist, 0o600)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    source, snap, available, reason = _load_vip_snapshot_fail_closed("")
    assert available is True
    assert reason is None
    assert source is not None
    assert snap is not None
    assert snap.address_count == 1


def test_vip_diagnostics_reports_exact_missing_error_not_generic_class(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "empty-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    from jaeger_macos.mail_steward.vip import diagnose_vip_source
    diag = diagnose_vip_source(None)
    assert diag["load_ok"] is False
    assert diag["error_class"] in {"VIPSourceError", "FileNotFoundError"}
    assert diag["error"]
    assert "VIPSourceError" != diag["error"] or "missing" in str(diag["error"]).lower()
    assert "EmailAddresses" not in json.dumps(diag)
    assert "@" not in str(diag.get("error") or "")


def test_list_messages_does_not_hardcode_vip_source_error(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "empty-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    store = InMemoryMailStore()
    store.add_message(MessageSnapshot(
        rfc_message_id="<no-vip@fictional.example>",
        account_id="iCloud",
        mailbox="INBOX",
        sender="bot@fictional.example",
        subject="synthetic",
        is_vip=None,
    ))
    svc = MailStewardAddonService(tmp_path / "state")
    svc.set_synthetic_runtime(message_fetcher=lambda _s: [], adapter=store)
    listed = svc.list_messages(account="iCloud", mailbox="INBOX", limit=1)
    assert listed["ok"] is True
    assert listed.get("vip_unavailable_reason") != "VIPSourceError"
    assert listed["vip_diagnostics"]["load_ok"] is False
    assert "missing" in str(listed["vip_unavailable_reason"]).lower() or listed["vip_unavailable_reason"] != "VIPSourceError"
    dump = json.dumps(listed)
    assert "vip@fictional" not in dump


def test_mail_pilot_and_vip_tools_registered_no_write(tmp_path: Path) -> None:
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.permissions import is_external_effect_tool
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.plugin_runtime.install("mail-manager")
    assert rt.plugin_runtime.set_enabled("mail-manager", True)["loaded"]
    try:
        vip = rt.tools.execute("mail_vip_diagnostics", {}, actor="owner:local")
        payload = vip if isinstance(vip, dict) else json.loads(vip.output)
        assert payload["ok"] is True
        assert payload["live_operation"] is False
        assert "error" in payload
        assert payload.get("entry_count") is None or isinstance(payload.get("entry_count"), int)
        pilot = rt.tools.execute("mail_pilot", {}, actor="owner:local")
        prow = pilot if isinstance(pilot, dict) else json.loads(pilot.output)
        assert prow["ok"] is True
        assert prow["live_operation"] is False
        assert prow["preferred_command"] == "mail_archive"
        accounts = {row["account"] for row in prow["providers"]}
        assert accounts == {"iCloud", "Yahoo!", "Google", "Exchange"}
        assert prow["execute_ready"] is False
        assert "addon_disabled" in prow["blocking_reasons"]
        for name in ("mail_move", "mail_archive", "mail_delete", "mail_tag"):
            assert is_external_effect_tool(name) is True
    finally:
        rt.close()

