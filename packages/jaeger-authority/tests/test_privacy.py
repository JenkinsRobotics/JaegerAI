"""Tests for deterministic DataSensitivity & Cloud Egress privacy classifier."""

from __future__ import annotations

from jaeger_authority import (
    DataSensitivity,
    classify_sensitivity,
    evaluate_cloud_egress,
    filter_items_for_egress,
)


def test_classify_sensitivity_and_cloud_egress() -> None:
    assert classify_sensitivity("Hello world", {"source": "public"}) == DataSensitivity.PUBLIC
    assert classify_sensitivity("My bank account number is 12345") == DataSensitivity.SENSITIVE
    assert classify_sensitivity("Here is my api_key=sk-abc12345") == DataSensitivity.SECRET

    # Financial/secret content blocked from cloud by default
    dec_fin = evaluate_cloud_egress("Please review my tax return and mortgage")
    assert dec_fin.cloud_allowed is False and dec_fin.sensitivity == DataSensitivity.SENSITIVE

    dec_sec = evaluate_cloud_egress("token: ghp_supersecret12345")
    assert dec_sec.cloud_allowed is False and dec_sec.sensitivity == DataSensitivity.SECRET

    # Normal coding/project text allowed unless local_only_mode is forced
    dec_ok = evaluate_cloud_egress("Refactor the React Virtual Office canvas")
    assert dec_ok.cloud_allowed is True

    dec_local = evaluate_cloud_egress("Refactor the React Virtual Office canvas", local_only_mode=True)
    assert dec_local.cloud_allowed is False


def test_filter_items_for_egress_produces_redacted_manifest() -> None:
    items = [
        {"content": "Build a wooden shelter in Minecraft"},
        {"content": "Patient diagnosis and prescription details"},
        {"content": "private_key = -----BEGIN RSA PRIVATE KEY-----"},
    ]
    kept, blocked = filter_items_for_egress(items)
    assert len(kept) == 1 and "Minecraft" in kept[0]["content"]
    assert len(blocked) == 2
    assert {b["sensitivity"] for b in blocked} == {"sensitive", "secret"}


def test_worker_summary_compounds_are_not_secret_keys():
    from jaeger_authority import evaluate_cloud_egress
    note = '[Reactive Worker Settlement — background workers finished] @alpha: review task-session architecture'
    assert evaluate_cloud_egress(note, local_only_mode=False).cloud_allowed
    assert not evaluate_cloud_egress(note, local_only_mode=True).cloud_allowed
    for key in ('sk-abc', 'sk-proj-test', 'xsk-ant-test', 'prefixsk-' + 'x' * 26, 'ghp_test'):
        assert not evaluate_cloud_egress(note + ' ' + key, local_only_mode=False).cloud_allowed


def test_reactive_identity_boundaries_not_a_legal_agreement():
    from jaeger_authority import evaluate_cloud_egress

    note = ('[Reactive Worker Settlement — background workers finished]\n'
            'Private relay messages: HTTP 403. Verification: duplicate delivery, identity boundaries an')
    assert evaluate_cloud_egress(note, local_only_mode=False).cloud_allowed
    assert not evaluate_cloud_egress(note, local_only_mode=True).cloud_allowed
    for marker in ('NDA', 'ndas', 'signed_NDA.pdf', 'NDA2026', 'non-disclosure agreement', 'access_token'):
        assert not evaluate_cloud_egress(note + ' ' + marker, local_only_mode=False).cloud_allowed
