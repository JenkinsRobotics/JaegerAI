"""Tests for SessionBrowserPolicy, SSRF/redaction guards, and MultiDomainBrowserController."""

from __future__ import annotations

from typing import Any

import pytest

from jaeger_tools import (
    MultiDomainBrowserController,
    PlaywrightCDPDriver,
    ScopedSecretVault,
    SessionBrowserPolicy,
    redact_dom_text,
)


class _FakeBrowserDriver:
    """Deterministic in-memory Playwright/CDP driver stub for policy boundary tests."""

    def __init__(
        self,
        *,
        pages: dict[str, str] | None = None,
        redirects: dict[str, str] | None = None,
        click_nav: dict[str, str] | None = None,
    ) -> None:
        self.pages = dict(pages or {})
        self.redirects = dict(redirects or {})
        self.click_nav = dict(click_nav or {})
        self.open_sessions: set[str] = set()
        self.closed_sessions: list[str] = []
        self.urls: dict[str, str] = {}
        self.filled: list[tuple[str, str, str]] = []
        self.navigations: list[str] = []

    def open_session(self, session_id: str) -> None:
        self.open_sessions.add(session_id)

    def navigate(self, session_id: str, url: str) -> dict[str, Any]:
        assert session_id in self.open_sessions
        self.navigations.append(url)
        final_url = self.redirects.get(url, url)
        self.urls[session_id] = final_url
        return {"url": final_url, "status": 200, "title": f"Page {final_url}"}

    def current_url(self, session_id: str) -> str:
        return self.urls.get(session_id, "")

    def extract_text(self, session_id: str, *, selector: str = "body") -> str:
        cur = self.urls.get(session_id, "")
        return self.pages.get(cur, f"Text for {cur} ({selector})")

    def click(self, session_id: str, selector: str) -> dict[str, Any]:
        if selector in self.click_nav:
            self.urls[session_id] = self.click_nav[selector]
        return {"selector": selector, "url": self.urls.get(session_id, "")}

    def fill(self, session_id: str, selector: str, value: str) -> dict[str, Any]:
        self.filled.append((session_id, selector, value))
        return {"selector": selector, "url": self.urls.get(session_id, "")}

    def screenshot(self, session_id: str) -> dict[str, Any]:
        return {"bytes": 1234, "url": self.urls.get(session_id, "")}

    def close_session(self, session_id: str) -> None:
        self.open_sessions.discard(session_id)
        self.closed_sessions.append(session_id)


def test_session_policy_allowlist_grants_ttl_and_revocation() -> None:
    now = [1000.0]
    policy = SessionBrowserPolicy(
        session_id="sess_research",
        allowed_domains=["docs.python.org", "*.github.com"],
        prohibited_domains=["evil.github.com"],
        clock=lambda: now[0],
    )
    assert policy.check_url("https://docs.python.org/3/").allowed is True
    assert policy.check_url("https://api.github.com/repos").allowed is True
    assert policy.check_url("https://evil.github.com/x").allowed is False
    assert policy.check_url("https://pypi.org/project/pytest/").allowed is False

    # Runtime session grant requires explicit owner approval.
    with pytest.raises(PermissionError):
        policy.grant_domain("pypi.org", owner_approved=False)

    grant = policy.grant_domain("pypi.org", owner_approved=True, ttl_seconds=60.0, reason="check release")
    assert grant.domain == "pypi.org"
    assert policy.check_url("https://pypi.org/project/pytest/").allowed is True

    # Prohibited, raw IP, localhost, metadata, and wildcard-all grants are always rejected.
    with pytest.raises(PermissionError):
        policy.grant_domain("evil.github.com", owner_approved=True)
    with pytest.raises(PermissionError):
        policy.grant_domain("169.254.169.254", owner_approved=True)
    with pytest.raises(PermissionError):
        policy.grant_domain("localhost", owner_approved=True)
    with pytest.raises(ValueError):
        policy.grant_domain("*", owner_approved=True)

    # Grant expires automatically after TTL.
    now[0] = 1061.0
    assert policy.granted_domains() == ()
    assert policy.check_url("https://pypi.org/project/pytest/").allowed is False

    # Explicit revoke removes active grant immediately.
    policy.grant_domain("arxiv.org", owner_approved=True)
    assert policy.check_url("https://arxiv.org/abs/1234").allowed is True
    assert policy.revoke_domain("arxiv.org") is True
    assert policy.check_url("https://arxiv.org/abs/1234").allowed is False


def test_ssrf_loopback_metadata_and_dns_rebinding_protection() -> None:
    dns_map = {
        "safe.example.com": ["93.184.216.34"],
        "rebind-meta.example.com": ["169.254.169.254"],
        "rebind-loop.example.com": ["127.0.0.1"],
        "rebind-lan.example.com": ["10.0.0.42"],
        "rebind-v6.example.com": ["::ffff:169.254.169.254"],
    }

    def _resolve(host: str) -> list[str]:
        if host not in dns_map:
            raise OSError(f"nxdomain: {host}")
        return dns_map[host]

    policy = SessionBrowserPolicy(
        session_id="sess_ssrf",
        allowed_domains=["*.example.com"],
        dns_resolver=_resolve,
    )

    assert policy.check_url("https://safe.example.com/index.html").allowed is True

    blocked_urls = [
        "http://127.0.0.1:8790/v1/health",
        "http://localhost:3000/",
        "http://sub.localhost/admin",
        "http://[::1]:8000/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://10.0.0.1/internal",
        "http://172.16.5.4/internal",
        "http://192.168.1.1/router",
        "http://100.64.0.1/cgnat",
        "http://0.0.0.0/",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pass@safe.example.com/",
        "https://rebind-meta.example.com/",
        "https://rebind-loop.example.com/",
        "https://rebind-lan.example.com/",
        "https://rebind-v6.example.com/",
        "https://unresolvable.example.com/",
    ]
    for url in blocked_urls:
        res = policy.check_url(url)
        assert res.allowed is False, f"expected SSRF block for {url}, got {res}"

    # Even with explicit allow_loopback=True, cloud metadata remains strictly blocked.
    loop_policy = SessionBrowserPolicy(
        session_id="sess_local",
        allowed_domains=["127.0.0.1", "localhost"],
        allow_loopback=True,
    )
    assert loop_policy.check_url("http://127.0.0.1:8080/preview").allowed is True
    assert loop_policy.check_url("http://169.254.169.254/latest/meta-data").allowed is False
    assert loop_policy.check_url("http://metadata.google.internal/").allowed is False


def test_secret_pattern_and_vault_redaction_on_extracted_dom_text() -> None:
    vault = ScopedSecretVault()
    vault.register("portal_cookie", "MyTopSecretCookie99", domains=["portal.example.com"])

    raw_dom = (
        "Welcome user!\n"
        "Cookie: MyTopSecretCookie99\n"
        "OpenAI: sk-proj-abcdefghijklmnopqrstuvwxyz1234\n"
        "GitHub: ghp_1234567890abcdefghij1234567890ab\n"
        "AWS: AKIAIOSFODNN7EXAMPLE\n"
        "Auth: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF1234567890\n"
        "Config: api_key=supersecretvalue12345\n"
    )
    redacted, count = redact_dom_text(raw_dom, vault=vault)
    assert count >= 6
    assert "<secret:portal_cookie>" in redacted
    for leaked in (
        "MyTopSecretCookie99",
        "sk-proj-abcdefghijklmnopqrstuvwxyz1234",
        "ghp_1234567890abcdefghij1234567890ab",
        "AKIAIOSFODNN7EXAMPLE",
        "eyJhbGciOiJIUzI1NiJ9",
        "supersecretvalue12345",
    ):
        assert leaked not in redacted


def test_controller_multi_domain_flow_redaction_redirects_secrets_and_estop() -> None:
    vault = ScopedSecretVault()
    vault.register("github_token", "gh_secret_value_77", domains=["github.com"])

    driver = _FakeBrowserDriver(
        pages={
            "https://github.com/org/repo": "Repo page token=sk-live-secret1234567890abcdef and gh_secret_value_77",
            "https://docs.python.org/3/": "Python 3 documentation",
        },
        redirects={
            "https://github.com/open-redirect": "http://169.254.169.254/latest/meta-data/",
        },
        click_nav={
            "#escape": "https://untrusted.evil.org/steal",
        },
    )
    policy = SessionBrowserPolicy(session_id="sess_multi", allowed_domains=["github.com"])
    ctrl = MultiDomainBrowserController(policy=policy, driver=driver, secret_vault=vault)

    # 1. Navigate allowed domain and verify DOM redaction.
    nav = ctrl.navigate("https://github.com/org/repo")
    assert nav.ok is True
    txt = ctrl.extract_text()
    assert txt.ok is True
    assert txt.redactions_applied >= 2
    assert "sk-live-secret1234567890abcdef" not in txt.data["text"]
    assert "gh_secret_value_77" not in txt.data["text"]
    assert "<secret:github_token>" in txt.data["text"]

    # 2. Scoped secret fill works on authorized origin and does not log secret value.
    filled = ctrl.fill("#token-input", secret_name="github_token")
    assert filled.ok is True
    assert driver.filled[-1] == ("sess_multi", "#token-input", "gh_secret_value_77")
    assert "gh_secret_value_77" not in str(ctrl.audit_log)

    # 3. Second domain blocked until session grant is approved; secret rejected on second domain.
    assert ctrl.navigate("https://docs.python.org/3/").ok is False
    policy.grant_domain("docs.python.org", owner_approved=True)
    assert ctrl.navigate("https://docs.python.org/3/").ok is True
    bad_fill = ctrl.fill("#search", secret_name="github_token")
    assert bad_fill.ok is False
    assert "not authorized" in bad_fill.blocked_reason

    # 4. Open-redirect to cloud metadata aborts and closes driver session.
    redir = ctrl.navigate("https://github.com/open-redirect")
    assert redir.ok is False
    assert "redirect target blocked" in redir.blocked_reason
    assert "sess_multi" not in driver.open_sessions

    # 5. Post-click navigation to unauthorized domain also aborts and closes session.
    assert ctrl.navigate("https://github.com/org/repo").ok is True
    bad_click = ctrl.click("#escape")
    assert bad_click.ok is False
    assert "post-click navigation blocked" in bad_click.blocked_reason
    assert "sess_multi" not in driver.open_sessions

    # 6. E-Stop fail-closed abort closes active session and blocks all operations until owner releases.
    assert ctrl.navigate("https://github.com/org/repo").ok is True
    assert "sess_multi" in driver.open_sessions
    ctrl.latch_estop("owner_panic")
    assert "sess_multi" not in driver.open_sessions
    assert ctrl.navigate("https://github.com/org/repo").ok is False
    assert ctrl.extract_text().ok is False
    assert ctrl.screenshot().ok is False
    assert ctrl.release_estop() is False
    assert ctrl.release_estop(owner_approved=True) is True
    assert ctrl.navigate("https://github.com/org/repo").ok is True
    assert ctrl.screenshot().ok is True

    snap = ctrl.status()
    assert snap["session_id"] == "sess_multi"
    assert snap["estop_latched"] is False
    assert "docs.python.org" in snap["granted_domains"]
    ctrl.close()
    assert isinstance(PlaywrightCDPDriver(), PlaywrightCDPDriver)
