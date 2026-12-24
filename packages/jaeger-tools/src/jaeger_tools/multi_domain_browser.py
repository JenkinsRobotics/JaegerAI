"""Session-scoped multi-domain browser automation policy & controller.

Provides fail-closed multi-domain browsing for JaegerAI with:
- ``SessionBrowserPolicy``: static domain allowlists, owner-approved runtime session
  grants with optional TTL, prohibited domains, and SSRF / loopback / cloud metadata
  IP & DNS-rebinding protection.
- ``redact_dom_text``: strips vault credentials and common secret token shapes from
  extracted DOM text before it reaches model context or logs.
- ``MultiDomainBrowserController``: E-Stop fail-closed abort, post-navigation redirect
  policy re-validation, scoped secret injection, and pluggable Playwright/CDP driver port.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import ipaddress
import logging
import re
import socket
import threading
import time
from typing import Any, Callable, Iterable, Protocol
from urllib.parse import urlsplit

from .browser_guard import DomainCheckResult, ScopedSecretVault, _host_matches

logger = logging.getLogger(__name__)

_METADATA_HOSTNAMES: frozenset[str] = frozenset({
    "metadata.google.internal", "metadata.goog", "metadata.azure.internal",
    "metadata.aws.internal", "instance-data", "instance-data.ec2.internal",
    "169.254.169.254", "fd00:ec2::254",
})
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|rk|pk)-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{12,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{25,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}\b", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(
        r"(?i)\b((?:api[_-]?key|secret[_-]?key|access[_-]?token|refresh[_-]?token|password|passwd|private[_-]?key)\s*[:=]\s*)['\"]?([A-Za-z0-9._~+/=!@#$%^&*-]{8,})['\"]?"
    ),
)


def _normalize_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    clean = (raw or "").strip().strip("[]").split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError as exc:
        logger.debug("Host %r is not an IP literal (%s)", clean, exc)
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _ssrf_reason_for_ip(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_loopback: bool
) -> str | None:
    if addr.is_link_local or str(addr) in ("169.254.169.254", "fd00:ec2::254"):
        return f"cloud metadata / link-local IP blocked (SSRF): {addr}"
    if addr.is_loopback:
        return None if allow_loopback else f"loopback IP blocked (SSRF): {addr}"
    if addr.is_unspecified:
        return f"unspecified IP blocked (SSRF): {addr}"
    if addr.is_private or addr.is_multicast or addr.is_reserved:
        return f"private/non-public IP blocked (SSRF): {addr}"
    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
        return f"CGNAT IP blocked (SSRF): {addr}"
    return None


def _default_dns_resolver(hostname: str) -> list[str]:
    return sorted({str(info[4][0]) for info in socket.getaddrinfo(hostname, None) if info and info[4]})


def redact_dom_text(text: str, *, vault: ScopedSecretVault | None = None) -> tuple[str, int]:
    """Redact vault secrets and common credential/token shapes from extracted DOM text."""
    out = str(text or "")
    redactions = 0
    if vault is not None:
        masked = vault.redact(out)
        if masked != out:
            redactions += 1
            out = masked
    for pat in _SECRET_PATTERNS:
        out, n = pat.subn(r"\1[REDACTED_SECRET]" if pat.groups == 2 else "[REDACTED_SECRET]", out)
        redactions += n
    return out, redactions


@dataclass(frozen=True)
class SessionDomainGrant:
    """Explicit owner-approved runtime grant extending a session's domain allowlist."""

    domain: str
    granted_at: float
    expires_at: float | None = None
    reason: str = ""

    def is_expired(self, *, now: float | None = None) -> bool:
        return self.expires_at is not None and (time.time() if now is None else float(now)) >= self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SessionBrowserPolicy:
    """Session-scoped multi-domain allowlist, runtime grants, and SSRF protection."""

    def __init__(
        self, *, session_id: str, allowed_domains: Iterable[str] = (), prohibited_domains: Iterable[str] = (),
        allow_loopback: bool = False, block_ip_literals: bool = True, resolve_dns: bool = False,
        dns_resolver: Callable[[str], Iterable[str]] | None = None, clock: Callable[[], float] | None = None,
    ) -> None:
        self.session_id = (session_id or "default").strip() or "default"
        self.allowed_domains = tuple(d.strip().lower() for d in allowed_domains if d and d.strip())
        self.prohibited_domains = tuple(d.strip().lower() for d in prohibited_domains if d and d.strip())
        self.allow_loopback = bool(allow_loopback)
        self.block_ip_literals = bool(block_ip_literals)
        self.resolve_dns = bool(resolve_dns or dns_resolver is not None)
        self._dns_resolver = dns_resolver or _default_dns_resolver
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._grants: dict[str, SessionDomainGrant] = {}

    def grant_domain(
        self, domain: str, *, owner_approved: bool = False, ttl_seconds: float | None = None, reason: str = ""
    ) -> SessionDomainGrant:
        """Grant an additional domain for this session only (requires explicit owner approval)."""
        if owner_approved is not True:
            raise PermissionError("grant_domain requires owner_approved=True")
        clean = (domain or "").strip().lower().rstrip(".")
        if "://" in clean:
            clean = (urlsplit(clean).hostname or "").strip().lower().rstrip(".")
        if not clean or clean in ("*", "*.*") or "/" in clean or " " in clean:
            raise ValueError(f"invalid domain grant pattern: {domain!r}")
        if clean in _METADATA_HOSTNAMES or clean == "localhost" or clean.endswith(".localhost"):
            raise PermissionError(f"refusing to grant loopback/metadata host: {clean!r}")
        if _normalize_ip(clean) is not None:
            raise PermissionError(f"refusing to grant raw IP literal: {clean!r}")
        for blocked in self.prohibited_domains:
            if _host_matches(clean, blocked):
                raise PermissionError(f"domain {clean!r} matches prohibited rule {blocked!r}")
        now = float(self._clock())
        expires = (now + max(1.0, float(ttl_seconds))) if ttl_seconds is not None else None
        grant = SessionDomainGrant(domain=clean, granted_at=now, expires_at=expires, reason=reason.strip())
        with self._lock:
            self._grants[clean] = grant
        return grant

    def revoke_domain(self, domain: str) -> bool:
        with self._lock:
            return self._grants.pop((domain or "").strip().lower().rstrip("."), None) is not None

    def granted_domains(self) -> tuple[str, ...]:
        now = float(self._clock())
        with self._lock:
            for k in [k for k, g in self._grants.items() if g.is_expired(now=now)]:
                self._grants.pop(k, None)
            return tuple(sorted(self._grants.keys()))

    def _check_ssrf(self, host: str) -> str | None:
        low = host.strip().lower().rstrip(".")
        if low in _METADATA_HOSTNAMES:
            return f"cloud metadata host blocked (SSRF): {low}"
        if low == "localhost" or low.endswith(".localhost"):
            return None if self.allow_loopback else f"loopback host blocked (SSRF): {low}"
        if (ip_addr := _normalize_ip(low)) is not None:
            if (ssrf := _ssrf_reason_for_ip(ip_addr, allow_loopback=self.allow_loopback)) is not None:
                return ssrf
            if self.block_ip_literals and not (self.allow_loopback and ip_addr.is_loopback):
                return f"direct IP navigation blocked: {low}"
            return None
        if not self.resolve_dns:
            return None
        try:
            resolved = list(self._dns_resolver(low) or ())
        except OSError as exc:
            return f"DNS resolution failed for {low} (fail-closed): {exc}"
        if not resolved:
            return f"DNS resolution returned no addresses for {low} (fail-closed)"
        for raw_ip in resolved:
            if (addr := _normalize_ip(str(raw_ip))) is not None:
                if (ssrf := _ssrf_reason_for_ip(addr, allow_loopback=self.allow_loopback)) is not None:
                    return f"DNS resolved {low} to blocked address ({ssrf})"
        return None

    def check_url(self, url: str) -> DomainCheckResult:
        raw = (url or "").strip()
        parsed = urlsplit(raw)
        scheme, host = parsed.scheme.lower(), (parsed.hostname or "").strip().lower().rstrip(".")
        if scheme not in ("http", "https") or not host:
            return DomainCheckResult(False, raw, host, "only http/https URLs with a hostname are allowed")
        if parsed.username or parsed.password:
            return DomainCheckResult(False, raw, host, "credentials in URL are not allowed")
        if (ssrf_reason := self._check_ssrf(host)) is not None:
            return DomainCheckResult(False, raw, host, ssrf_reason)
        for blocked in self.prohibited_domains:
            if _host_matches(host, blocked):
                return DomainCheckResult(False, raw, host, f"domain matches prohibited rule: {blocked}")
        effective_allow = self.allowed_domains + self.granted_domains()
        if not effective_allow:
            return DomainCheckResult(False, raw, host, "no allowed domains configured or granted for session (fail-closed)")
        if not any(_host_matches(host, pattern) for pattern in effective_allow):
            return DomainCheckResult(False, raw, host, f"domain not in session allowlist: {host}")
        return DomainCheckResult(True, raw, host, "allowed")


class BrowserDriverPort(Protocol):
    """Pluggable Playwright / CDP browser driver interface."""

    def open_session(self, session_id: str) -> None: ...
    def navigate(self, session_id: str, url: str) -> dict[str, Any]: ...
    def current_url(self, session_id: str) -> str: ...
    def extract_text(self, session_id: str, *, selector: str = "body") -> str: ...
    def click(self, session_id: str, selector: str) -> dict[str, Any]: ...
    def fill(self, session_id: str, selector: str, value: str) -> dict[str, Any]: ...
    def screenshot(self, session_id: str) -> dict[str, Any]: ...
    def close_session(self, session_id: str) -> None: ...


class PlaywrightCDPDriver:
    """Lazy Playwright / CDP driver adapter (never imported until opened)."""

    def __init__(self, *, cdp_url: str = "", headless: bool = True, timeout_ms: int = 15000) -> None:
        self._cdp_url = (cdp_url or "").strip()
        self._headless = bool(headless)
        self._timeout_ms = max(1000, int(timeout_ms))
        self._playwright: Any = None
        self._browser: Any = None
        self._pages: dict[str, Any] = {}

    def open_session(self, session_id: str) -> None:
        if session_id in self._pages:
            return
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
        if self._playwright is None:
            self._playwright = sync_playwright().start()
            self._browser = (
                self._playwright.chromium.connect_over_cdp(self._cdp_url)
                if self._cdp_url else self._playwright.chromium.launch(headless=self._headless)
            )
        self._pages[session_id] = self._browser.new_context().new_page()

    def _page(self, session_id: str) -> Any:
        if session_id not in self._pages:
            raise RuntimeError(f"browser session {session_id!r} is not open")
        return self._pages[session_id]

    def navigate(self, session_id: str, url: str) -> dict[str, Any]:
        page = self._page(session_id)
        resp = page.goto(url, wait_until="domcontentloaded", timeout=self._timeout_ms)
        return {"url": str(page.url), "status": int(resp.status) if resp is not None else 0, "title": str(page.title())}

    def current_url(self, session_id: str) -> str:
        return str(self._page(session_id).url)

    def extract_text(self, session_id: str, *, selector: str = "body") -> str:
        return str(self._page(session_id).locator(selector).first.inner_text(timeout=self._timeout_ms))

    def click(self, session_id: str, selector: str) -> dict[str, Any]:
        page = self._page(session_id)
        page.locator(selector).first.click(timeout=self._timeout_ms)
        return {"selector": selector, "url": str(page.url)}

    def fill(self, session_id: str, selector: str, value: str) -> dict[str, Any]:
        page = self._page(session_id)
        page.locator(selector).first.fill(value, timeout=self._timeout_ms)
        return {"selector": selector, "url": str(page.url)}

    def screenshot(self, session_id: str) -> dict[str, Any]:
        page = self._page(session_id)
        return {"bytes": len(page.screenshot(full_page=False)), "url": str(page.url)}

    def close_session(self, session_id: str) -> None:
        if (page := self._pages.pop(session_id, None)) is not None:
            page.context.close()
        if not self._pages and self._browser is not None:
            self._browser.close()
            self._browser = None
        if not self._pages and self._playwright is not None:
            self._playwright.stop()
            self._playwright = None


@dataclass(frozen=True)
class BrowserActionResult:
    """Structured outcome for a session-scoped multi-domain browser action."""

    ok: bool
    action: str
    session_id: str
    url: str = ""
    blocked_reason: str = ""
    redactions_applied: int = 0
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MultiDomainBrowserController:
    """E-Stop-gated, policy-enforcing multi-domain browser controller."""

    def __init__(
        self, *, policy: SessionBrowserPolicy, driver: BrowserDriverPort,
        secret_vault: ScopedSecretVault | None = None, estop_latched: bool = False,
        estop_check: Callable[[], bool] | None = None,
    ) -> None:
        self._policy = policy
        self._driver = driver
        self._vault = secret_vault
        self._lock = threading.RLock()
        self._estop_latched = bool(estop_latched)
        self._estop_reason = "initial_estop_latch" if estop_latched else ""
        self._estop_check = estop_check
        self._session_open = False
        self._audit_log: list[dict[str, Any]] = []

    @property
    def policy(self) -> SessionBrowserPolicy:
        return self._policy

    @property
    def audit_log(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(self._audit_log)

    def is_estop_latched(self) -> bool:
        with self._lock:
            if self._estop_latched:
                return True
        if self._estop_check is None:
            return False
        try:
            return bool(self._estop_check())
        except Exception:  # noqa: BLE001
            logger.exception("External E-Stop check failed in MultiDomainBrowserController; failing closed")
            return True

    def latch_estop(self, reason: str = "operator_estop") -> None:
        """Fail-closed abort: latch E-Stop and immediately close any open browser session."""
        with self._lock:
            self._estop_latched = True
            self._estop_reason = (reason or "operator_estop").strip()
            was_open = self._session_open
            self._session_open = False
        if was_open:
            try:
                self._driver.close_session(self._policy.session_id)
            except Exception:  # noqa: BLE001
                logger.exception("Error closing browser session during E-Stop abort")
        self._record("estop_latch", ok=True, url="", detail=self._estop_reason)

    def release_estop(self, *, owner_approved: bool = False) -> bool:
        if owner_approved is not True:
            return False
        with self._lock:
            self._estop_latched = False
            self._estop_reason = ""
            return True

    def _record(self, action: str, *, ok: bool, url: str, detail: str = "") -> None:
        with self._lock:
            self._audit_log.append({
                "timestamp": time.time(), "session_id": self._policy.session_id,
                "action": action, "ok": ok, "url": url, "detail": detail,
            })

    def _fail(self, action: str, url: str, reason: str) -> BrowserActionResult:
        self._record(action, ok=False, url=url, detail=reason)
        return BrowserActionResult(
            ok=False, action=action, session_id=self._policy.session_id, url=url, blocked_reason=reason
        )

    def _abort_if_estop(self, action: str, url: str = "") -> BrowserActionResult | None:
        if not self.is_estop_latched():
            return None
        return self._fail(action, url, f"aborted by E-Stop latch ({self._estop_reason or 'latched'})")

    def _ensure_session(self) -> None:
        with self._lock:
            if not self._session_open:
                self._driver.open_session(self._policy.session_id)
                self._session_open = True

    def _validate_active_page(self, action: str) -> tuple[str, BrowserActionResult | None]:
        if not self._session_open:
            return "", self._fail(action, "", "no active browser page; call navigate() first")
        cur = self._driver.current_url(self._policy.session_id)
        chk = self._policy.check_url(cur)
        if not chk.allowed:
            self.close()
            return cur, self._fail(action, cur, f"active page URL violates session policy: {chk.reason}")
        return cur, None

    def _ok(self, action: str, url: str, data: dict[str, Any], *, redactions: int = 0) -> BrowserActionResult:
        return BrowserActionResult(
            ok=True, action=action, session_id=self._policy.session_id,
            url=url, redactions_applied=redactions, data=data,
        )

    def navigate(self, url: str) -> BrowserActionResult:
        if (stopped := self._abort_if_estop("navigate", url=url)) is not None:
            return stopped
        if not (chk := self._policy.check_url(url)).allowed:
            return self._fail("navigate", url, chk.reason)
        self._ensure_session()
        nav_data = dict(self._driver.navigate(self._policy.session_id, url) or {})
        final_url = str(nav_data.get("url") or self._driver.current_url(self._policy.session_id) or url)
        if not (post := self._policy.check_url(final_url)).allowed:
            self.close()
            return self._fail("navigate", final_url, f"redirect target blocked by session policy: {post.reason}")
        self._record("navigate", ok=True, url=final_url)
        return self._ok("navigate", final_url, nav_data)

    def extract_text(self, selector: str = "body") -> BrowserActionResult:
        if (stopped := self._abort_if_estop("extract_text")) is not None:
            return stopped
        cur, err = self._validate_active_page("extract_text")
        if err is not None:
            return err
        safe_text, redactions = redact_dom_text(
            self._driver.extract_text(self._policy.session_id, selector=selector), vault=self._vault
        )
        self._record("extract_text", ok=True, url=cur, detail=f"redactions={redactions}")
        return self._ok("extract_text", cur, {"selector": selector, "text": safe_text}, redactions=redactions)

    def click(self, selector: str) -> BrowserActionResult:
        if (stopped := self._abort_if_estop("click")) is not None:
            return stopped
        cur, err = self._validate_active_page("click")
        if err is not None:
            return err
        res = dict(self._driver.click(self._policy.session_id, selector) or {})
        after_url = str(res.get("url") or self._driver.current_url(self._policy.session_id) or cur)
        if not (post := self._policy.check_url(after_url)).allowed:
            self.close()
            return self._fail("click", after_url, f"post-click navigation blocked by session policy: {post.reason}")
        self._record("click", ok=True, url=after_url, detail=f"selector={selector}")
        return self._ok("click", after_url, res)

    def fill(self, selector: str, value: str = "", *, secret_name: str | None = None) -> BrowserActionResult:
        if (stopped := self._abort_if_estop("fill")) is not None:
            return stopped
        cur, err = self._validate_active_page("fill")
        if err is not None:
            return err
        resolved_val = value
        if secret_name:
            if self._vault is None:
                return self._fail("fill", cur, f"no ScopedSecretVault configured for secret {secret_name!r}")
            try:
                resolved_val = self._vault.resolve_for_url(secret_name, cur)
            except (KeyError, PermissionError) as exc:
                return self._fail("fill", cur, str(exc))
        res = dict(self._driver.fill(self._policy.session_id, selector, resolved_val) or {})
        src = f"secret:{secret_name}" if secret_name else "literal"
        self._record("fill", ok=True, url=cur, detail=f"selector={selector} source={src}")
        return self._ok("fill", cur, res)

    def screenshot(self) -> BrowserActionResult:
        if (stopped := self._abort_if_estop("screenshot")) is not None:
            return stopped
        cur, err = self._validate_active_page("screenshot")
        if err is not None:
            return err
        res = dict(self._driver.screenshot(self._policy.session_id) or {})
        self._record("screenshot", ok=True, url=cur)
        return self._ok("screenshot", cur, res)

    def close(self) -> None:
        with self._lock:
            was_open = self._session_open
            self._session_open = False
        if was_open:
            self._driver.close_session(self._policy.session_id)
            self._record("close", ok=True, url="")

    def status(self) -> dict[str, Any]:
        return {
            "session_id": self._policy.session_id, "session_open": self._session_open,
            "estop_latched": self.is_estop_latched(), "allowed_domains": list(self._policy.allowed_domains),
            "granted_domains": list(self._policy.granted_domains()), "audit_count": len(self.audit_log),
        }


__all__ = [
    "BrowserActionResult", "BrowserDriverPort", "MultiDomainBrowserController",
    "PlaywrightCDPDriver", "SessionBrowserPolicy", "SessionDomainGrant", "redact_dom_text",
]
