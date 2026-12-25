"""Tests for information-flow taint tracking and credential stripping."""

from __future__ import annotations

import pytest

from jaeger_authority import (
    TaintedValue,
    TaintLabel,
    TaintPolicy,
    TaintSet,
    TaintViolationError,
    auto_detect_taint,
    declassify,
    propagate_taint,
    strip_credentials,
)


def test_taint_set_immutability_and_operations() -> None:
    empty = TaintSet()
    assert not empty
    assert empty.to_list() == []

    a = TaintSet.from_labels(TaintLabel.HEALTH, TaintLabel.USER_PRIVATE)
    b = TaintSet.from_labels(TaintLabel.PII)
    merged = a.union(b)

    assert merged.has(TaintLabel.HEALTH)
    assert merged.has(TaintLabel.USER_PRIVATE)
    assert merged.has(TaintLabel.PII)
    assert not merged.has(TaintLabel.SECRET)
    assert merged.to_list() == ["health", "pii", "user_private"]
    # Original sets remain untouched
    assert not a.has(TaintLabel.PII)

    reduced = merged.without(TaintLabel.PII)
    assert not reduced.has(TaintLabel.PII)
    assert reduced.has(TaintLabel.HEALTH)


def test_tainted_value_propagation_and_map() -> None:
    tv = TaintedValue(value="hello", taint=TaintSet.from_labels(TaintLabel.EXTERNAL), source="webhook")
    mapped = tv.map(lambda s: f"{s} user@example.com")
    assert mapped.value == "hello user@example.com"
    assert mapped.taint.has(TaintLabel.EXTERNAL)
    assert mapped.taint.has(TaintLabel.PII)

    merged = tv.merge_taint(TaintSet.from_labels(TaintLabel.USER_PRIVATE))
    assert merged.taint.has(TaintLabel.USER_PRIVATE)
    assert not tv.taint.has(TaintLabel.USER_PRIVATE)


def test_policy_blocks_secret_everywhere_even_with_override_attempt() -> None:
    policy = TaintPolicy()
    secret_val = TaintedValue(value="top-secret", taint=TaintSet.from_labels(TaintLabel.SECRET))

    for sink in (
        "cloud_prompt",
        "external_channel",
        "analytics",
        "public_artifact",
        "file_write",
        "code_interpreter",
        "custom_unknown_sink",
    ):
        assert policy.check(sink, secret_val) is not None
        with pytest.raises(TaintViolationError) as exc_info:
            policy.enforce(sink, secret_val, authorized_labels=(TaintLabel.SECRET,))
        assert exc_info.value.sink == sink
        assert TaintLabel.SECRET in exc_info.value.violating_labels


def test_policy_blocks_health_from_cloud_external_analytics_and_public() -> None:
    policy = TaintPolicy()
    health_val = TaintedValue(
        value={"workout": "Running"},
        taint=TaintSet.from_labels(TaintLabel.HEALTH, TaintLabel.USER_PRIVATE),
    )

    for sink in ("cloud_prompt", "external_channel", "analytics", "public_artifact"):
        with pytest.raises(TaintViolationError) as exc_info:
            policy.guard(sink, health_val)
        assert TaintLabel.HEALTH in exc_info.value.violating_labels

    # Local file_write is allowed for non-secret health exports
    assert policy.guard("file_write", health_val) == {"workout": "Running"}


def test_policy_blocks_pii_and_user_private_on_public_and_analytics_unless_authorized_or_declassified() -> None:
    policy = TaintPolicy()
    private_val = TaintedValue(
        value="alice@example.com",
        taint=TaintSet.from_labels(TaintLabel.PII, TaintLabel.USER_PRIVATE),
    )

    for sink in ("public_artifact", "analytics"):
        with pytest.raises(TaintViolationError):
            policy.enforce(sink, private_val)

        # Explicit authorization for PII + USER_PRIVATE permits flow
        assert (
            policy.guard(
                sink,
                private_val,
                authorized_labels=(TaintLabel.PII, TaintLabel.USER_PRIVATE),
            )
            == "alice@example.com"
        )

    # Declassification requires non-empty audit reason
    with pytest.raises(ValueError):
        declassify(private_val.taint, TaintLabel.PII, reason="   ")

    sanitized_taint = declassify(
        declassify(private_val.taint, TaintLabel.PII, reason="redacted email"),
        TaintLabel.USER_PRIVATE,
        reason="owner approved publication",
    )
    assert policy.check("public_artifact", sanitized_taint) is None


def test_strip_credentials_redacts_all_supported_patterns() -> None:
    openai_key = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    anthropic_key = "sk-ant-" + "api03_ABCDEFGHIJKLMNOPQRSTUVWX"
    xai_key = "xai-" + "1234567890abcdefghijklmnop"
    gh_token = "ghp_" + "aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789"
    aws_key = "AKIAIOSFODNN7EXAMPLE"
    jwt_tok = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    bearer = "Bearer " + "super_secret_bearer_token_value_12345"
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEAtestkeybody\n-----END RSA PRIVATE KEY-----"

    sample = "\n".join([
        f"openai={openai_key}",
        f"anthropic={anthropic_key}",
        f"xai={xai_key}",
        f"gh={gh_token}",
        f"aws={aws_key}",
        f"jwt={jwt_tok}",
        f"auth={bearer}",
        pem,
    ])

    redacted, kinds = strip_credentials(sample)
    for raw_secret in (openai_key, anthropic_key, xai_key, gh_token, aws_key, jwt_tok, "super_secret_bearer_token_value_12345", "MIIEpAIBAAKCAQEAtestkeybody"):
        assert raw_secret not in redacted

    assert set(kinds) == {
        "private_key",
        "anthropic_key",
        "openai_key",
        "xai_key",
        "github_token",
        "aws_key",
        "jwt",
        "bearer_token",
    }

    clean_text = "Just a normal note about quarterly goals."
    assert strip_credentials(clean_text) == (clean_text, [])


def test_auto_detect_and_propagate_taint() -> None:
    detected = auto_detect_taint("Contact bob@example.com with key AKIAIOSFODNN7EXAMPLE")
    assert detected.has(TaintLabel.PII)
    assert detected.has(TaintLabel.SECRET)

    propagated = propagate_taint(TaintSet.from_labels(TaintLabel.EXTERNAL), "SSN 123-45-6789")
    assert propagated.has(TaintLabel.EXTERNAL)
    assert propagated.has(TaintLabel.PII)
