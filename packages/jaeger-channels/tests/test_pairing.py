"""Unit tests for ChannelPairingStore (H43 channel user authorization & DM pairing)."""

from __future__ import annotations

import time
import pytest

from jaeger_channels.pairing import ChannelPairingStore, PAIRING_CODE_ALPHABET, PairingConflict


def test_default_open_policy_allows_all_senders(tmp_path):
    store = ChannelPairingStore(tmp_path)
    assert store.get_policy("telegram") == "open"
    assert store.is_authorized("telegram", "user_1") is True
    assert store.check_inbound("telegram", "user_1") == {"authorized": True, "policy": "open"}


def test_pairing_policy_issues_idempotent_code_and_approves(tmp_path):
    store = ChannelPairingStore(tmp_path)
    store.set_policy("telegram", "pairing")
    assert store.get_policy("telegram") == "pairing"

    first = store.check_inbound("telegram", "tg_42", display_name="Alice")
    assert first["authorized"] is False
    assert first["policy"] == "pairing"
    assert first["pairing_required"] is True
    code = first["code"]
    assert len(code) == 8 and all(ch in PAIRING_CODE_ALPHABET for ch in code)

    second = store.check_inbound("telegram", "tg_42")
    assert second["code"] == code
    assert len(store.list_pending(channel="telegram")) == 1

    res = store.approve_code(f"{code[:4].lower()}-{code[4:].lower()}", label="Alice (DM)")
    assert res["request"]["status"] == "approved"
    assert res["approved"]["sender_id"] == "tg_42"
    assert res["approved"]["label"] == "Alice (DM)"
    assert store.is_authorized("telegram", "tg_42") is True
    assert store.check_inbound("telegram", "tg_42") == {"authorized": True, "policy": "pairing"}

    with pytest.raises(PairingConflict):
        store.approve_code(code)

    assert store.revoke_approved("telegram", "tg_42") is True
    assert store.revoke_approved("telegram", "tg_42") is False
    assert store.is_authorized("telegram", "tg_42") is False


def test_allowlist_policy_rejects_without_issuing_code(tmp_path):
    store = ChannelPairingStore(tmp_path)
    store.set_policy("slack", "allowlist")
    check = store.check_inbound("slack", "U999")
    assert check == {"authorized": False, "policy": "allowlist", "pairing_required": False}
    assert store.list_pending(channel="slack") == []

    store.add_approved("slack", "U999", label="Owner")
    assert store.is_authorized("slack", "U999") is True


def test_deny_and_expiry_and_queue_cap(tmp_path):
    store = ChannelPairingStore(tmp_path, max_pending_per_channel=2, max_pending_total=3)
    req1 = store.request_pairing("discord", "u1", display_name="User 1")
    req2 = store.request_pairing("discord", "u2", display_name="User 2")
    with pytest.raises(PairingConflict):
        store.request_pairing("discord", "u3")

    denied = store.deny_code(req1.code)
    assert denied["status"] == "denied"
    with pytest.raises(PairingConflict):
        store.approve_code(req1.code)

    with store._connect() as conn:
        conn.execute("UPDATE pairing_requests SET expires_at = ? WHERE code = ?", (time.time() - 5.0, req2.code))
        conn.commit()
    with pytest.raises(PairingConflict):
        store.approve_code(req2.code)
    assert store.list_pending(channel="discord") == []


def test_redacts_secrets_in_display_name_and_label(tmp_path):
    store = ChannelPairingStore(tmp_path)
    req = store.request_pairing("telegram", "u_sec", display_name="token sk-1234567890abcdef1234567890")
    assert "sk-1234567890abcdef1234567890" not in req.display_name
    approved = store.add_approved("telegram", "u_sec2", label="key ghp_abcdefghijklmnopqrstuvwxyz1234567890")
    assert "ghp_abcdefghijklmnopqrstuvwxyz1234567890" not in approved.label


def test_matrix_channel_pairing_roundtrip(tmp_path):
    store = ChannelPairingStore(tmp_path)
    store.set_policy("matrix", "pairing")
    check = store.check_inbound("matrix", "@alice:matrix.example.org", display_name="Alice")
    assert check["authorized"] is False
    assert check["policy"] == "pairing"
    assert check["pairing_required"] is True
    code = check["code"]
    approved = store.approve_code(code, label="Matrix owner")
    assert approved["request"]["status"] == "approved"
    assert approved["approved"]["channel"] == "matrix"
    assert approved["approved"]["sender_id"] == "@alice:matrix.example.org"
    assert store.is_authorized("matrix", "@alice:matrix.example.org") is True
