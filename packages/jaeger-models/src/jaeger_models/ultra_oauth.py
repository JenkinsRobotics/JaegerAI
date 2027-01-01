"""Native Google AI plan credentials. The registration and grant belong to one profile."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from .google_ai_ultra import (
    GOOGLE_AI_ULTRA_GRANT_TTL_SECONDS,
    GOOGLE_TOKEN_ENDPOINT,
    ULTRA_UNAVAILABLE,
    GoogleSubscriptionAuthError,
    PkceAuthStart,
    _s256_challenge,
    build_google_ultra_pkce_auth,
    save_google_ultra_credentials,
)
from .ultra_identity import verify_identity

# Release gate. Do not populate from user input, environment, or other providers.
APPROVED_CLIENTS: frozenset[str] = frozenset()
WEB_PORT = 8080
USER_AGENT = "JaegerAI/0.1.0-rc.1"
SCOPE = "https://www.googleapis.com/auth/generative-language.peruserquota"
SCOPES = ("openid", "email", "profile", SCOPE)
_SCOPE_NAMES = {
    "https://www.googleapis.com/auth/userinfo.email": "email",
    "https://www.googleapis.com/auth/userinfo.profile": "profile",
}
_LOCK = threading.RLock()
_REFRESH_LOCKS = tuple(threading.Lock() for _ in range(32))
_REAUTH = "Sign in again to use your Google AI plan."


class InvalidClient(GoogleSubscriptionAuthError):
    """The token endpoint rejected the configured registration."""


class InvalidGrant(GoogleSubscriptionAuthError):
    """Only a definitive grant rejection invalidates the current saved login."""


@contextmanager
def _commit(root: Path):
    """Serialize short disk updates without blocking logout during network I/O."""
    with _LOCK:
        if os.name != "posix":
            yield
            return
        import fcntl

        directory = grant_path(root).parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def grant_path(root: Path) -> Path:
    return root / "credentials" / "ultra_plan.json"


def _private_json(path: Path) -> dict:
    try:
        if path.parent.is_symlink() or path.is_symlink():
            return {}
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
            return {}
        if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077
                                   or path.parent.stat().st_mode & 0o022):
            return {}
        obj = json.loads(path.read_text(encoding="utf8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        logging.getLogger(__name__).debug("Ultra profile file missing or unreadable")
        return {}


def web_callback() -> str:
    # Google's registered Web redirect has no trailing slash. HTTP still requests "/".
    return f"http://127.0.0.1:{WEB_PORT}"


def registration(root: Path | None) -> dict:
    if not root:
        return {}
    config = root / "secrets" / "ultra_web.json"
    # An old Web export must not shadow an approved Desktop registration.
    # Keep an explicitly pinned Web test profile on its own client until unpinned.
    pin = os.environ.get("JAEGER_ULTRA_WEB_CLIENT_SHA256", "")
    if not pin or not config.exists():
        client = _private_json(root / "secrets" / "ultra_desktop.json").get("installed")
        if (isinstance(client, dict) and isinstance(client.get("client_id"), str)
                and client["client_id"] in APPROVED_CLIENTS and isinstance(client.get("client_secret", ""), str)):
            return {k: client[k] for k in ("client_id", "client_secret") if client.get(k)}
    if config.exists():
        web = _private_json(config).get("web")
        if not isinstance(web, dict) or web.get("redirect_uris") != [web_callback()]:
            return {}
        cid, secret = web.get("client_id"), web.get("client_secret")
        if not isinstance(cid, str) or not cid.strip() or not isinstance(secret, str) or not secret.strip():
            return {}
        # Private integration testing requires both a profile-local registration and
        # a matching process pin. This does not establish eligibility with Google.
        if cid not in APPROVED_CLIENTS and hashlib.sha256(cid.encode()).hexdigest() != pin:
            return {}
        return {"client_id": cid, "client_secret": secret, "redirect_uri": web_callback()}
    return {}


def begin(root: Path, port: int) -> PkceAuthStart:
    client = registration(root)
    if not client or not 0 < port <= 65535:
        raise GoogleSubscriptionAuthError(ULTRA_UNAVAILABLE)
    redirect = client.get("redirect_uri", f"http://127.0.0.1:{port}/oauth2callback")
    if urlsplit(redirect).port != port:
        raise GoogleSubscriptionAuthError(ULTRA_UNAVAILABLE)
    start = build_google_ultra_pkce_auth(client_id=client["client_id"], scopes=SCOPES, redirect_uri=redirect)
    return replace(start, authorize_url=start.authorize_url + "&nonce=" + secrets.token_urlsafe(32))


def _key(pem: str = ""):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    if not pem:
        return ec.generate_private_key(ec.SECP256R1())
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise GoogleSubscriptionAuthError(_REAUTH)
    return key


def _proof(key, code: str, nonce: str) -> str:
    import jwt
    from jwt.algorithms import ECAlgorithm

    public = json.loads(ECAlgorithm.to_jwk(key.public_key()))
    claims = {
        "jti": _s256_challenge(code) if code else secrets.token_urlsafe(32),
        "htu": GOOGLE_TOKEN_ENDPOINT, "htm": "POST", "iat": int(time.time()),
    }
    if nonce:
        claims["nonce"] = nonce
    return jwt.encode(claims, key, algorithm="ES256", headers={"typ": "dpop+jwt", "jwk": public})


def _token(form: dict, key, previous: dict, *, login_nonce: str | None = None) -> dict:
    from cryptography.hazmat.primitives import serialization

    now = int(time.time())
    nonce = previous.get("nonce", "")
    for attempt in range(2):
        proof = _proof(key, form.get("code", ""), nonce)
        try:
            response = httpx.post(GOOGLE_TOKEN_ENDPOINT, data=form, headers={"DPoP": proof},
                                  trust_env=False, follow_redirects=False, timeout=15)
            body = response.json()
        except (httpx.HTTPError, ValueError):
            raise GoogleSubscriptionAuthError("Google sign-in could not be verified.") from None
        if not isinstance(body, dict):
            raise GoogleSubscriptionAuthError(_REAUTH)
        challenge = response.headers.get("DPoP-Nonce")
        nonce = challenge or nonce
        if response.status_code == 200:
            break
        if response.status_code in (400, 401) and body.get("error") == "invalid_client":
            raise InvalidClient(_REAUTH)
        if response.status_code in (400, 401) and body.get("error") == "invalid_grant":
            raise InvalidGrant(_REAUTH)
        if (attempt or response.status_code not in (400, 401) or not challenge or
                (body.get("error") != "use_dpop_nonce" and
                 "use_dpop_nonce" not in response.headers.get("WWW-Authenticate", ""))):
            raise GoogleSubscriptionAuthError(_REAUTH)
    scopes = body.get("scope", previous.get("scope"))
    granted = {_SCOPE_NAMES.get(s, s) for s in scopes.split()} if isinstance(scopes, str) else set()
    if not {"openid", SCOPE} <= granted <= set(SCOPES):
        raise InvalidGrant("Google AI plan scope required.")
    subject = previous.get("subject")
    account = previous.get("account", {})
    if not previous or "id_token" in body:
        verified, details = verify_identity(body.get("id_token", ""), form["client_id"], login_nonce)
        if previous and verified != subject:
            raise InvalidGrant(_REAUTH)
        subject = verified
        account = {**account, **details}
        if "email" not in granted or not details.get("email"):
            account.pop("email", None)
        if "profile" not in granted:
            account.pop("name", None)
    access = body.get("access_token")
    refresh = body.get("refresh_token", previous.get("refresh_token"))
    if not all(isinstance(t, str) and t.strip() for t in (access, refresh)):
        raise GoogleSubscriptionAuthError(_REAUTH)
    ttl = body.get("expires_in")
    window = body.get("refresh_token_expires_in", GOOGLE_AI_ULTRA_GRANT_TTL_SECONDS)
    if any(type(t) is not int or t <= 0 for t in (ttl, window)):
        raise GoogleSubscriptionAuthError(_REAUTH)
    deadline = min(previous.get("deadline", now + GOOGLE_AI_ULTRA_GRANT_TTL_SECONDS), now + window)
    return {
        **{k: previous[k] for k in ("usage", "chat_access", "quota_missing") if k in previous},
        "client_id": form["client_id"], "scope": " ".join(s for s in SCOPES if s in granted),
        "subject": subject, "account": account,
        "access_token": access, "refresh_token": refresh,
        "expires_at": min(deadline, now + ttl), "deadline": deadline, "nonce": nonce,
        "key": key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption()).decode(),
    }


def exchange(root: Path, start: PkceAuthStart, code: str) -> dict:
    client = registration(root)
    params = parse_qs(urlsplit(start.authorize_url).query)
    nonces = params.get("nonce", [])
    port = urlsplit(start.redirect_uri).port
    expected = client.pop("redirect_uri", f"http://127.0.0.1:{port}/oauth2callback")
    if (not port or expected != start.redirect_uri or params.get("redirect_uri") != [expected]
            or not client or not code or len(nonces) != 1 or params.get("client_id") != [client["client_id"]]
            or params.get("scope") != [" ".join(SCOPES)]):
        raise GoogleSubscriptionAuthError(ULTRA_UNAVAILABLE)
    return _token({**client, "grant_type": "authorization_code", "code": code,
                   "redirect_uri": start.redirect_uri, "code_verifier": start.code_verifier}, _key(), {},
                  login_nonce=nonces[0])


def save(root: Path, record: dict) -> None:
    with _commit(root):
        if not record.get("client_id") or registration(root).get("client_id") != record["client_id"]:
            raise GoogleSubscriptionAuthError(ULTRA_UNAVAILABLE)
        save_google_ultra_credentials(record, grant_path(root))


def logout(root: Path) -> None:
    with _commit(root):
        path = grant_path(root)
        if path.parent.is_symlink() or path.is_symlink():
            raise GoogleSubscriptionAuthError(_REAUTH)
        path.unlink(missing_ok=True)


def _current(root: Path, client: dict) -> dict:
    rec = _private_json(grant_path(root))
    if not client or rec.get("client_id") != client.get("client_id"):
        return {}
    if not isinstance(rec.get("scope"), str) or not {"openid", SCOPE} <= set(rec["scope"].split()) <= set(SCOPES):
        return {}
    if not all(isinstance(rec.get(k), str) and rec[k] for k in ("access_token", "refresh_token", "key", "subject")):
        return {}
    if any(type(rec.get(k)) not in (int, float) for k in ("deadline", "expires_at")):
        return {}
    if not time.time() < rec["deadline"] <= time.time() + GOOGLE_AI_ULTRA_GRANT_TTL_SECONDS:
        return {}
    return rec


def display_account(root: Path) -> dict[str, str]:
    """Only the local owner's settings may display the verified Google account."""
    details = _current(root, registration(root)).get("account")
    if not isinstance(details, dict):
        return {}
    return {k: details[k] for k in ("name", "email") if isinstance(details.get(k), str) and details[k]}


def connected(root: Path | None) -> bool:
    return bool(root and _current(root, registration(root)))


def access_token(root: Path, *, rejected: str | None = None) -> str:
    with _REFRESH_LOCKS[hash(root.resolve()) % len(_REFRESH_LOCKS)]:
        client = registration(root)
        rec = _current(root, client)
        if not rec:
            raise GoogleSubscriptionAuthError(_REAUTH if client else ULTRA_UNAVAILABLE)
        if rejected is not None and rec["access_token"] != rejected:
            # Never replay the pending prompt under a different account.
            raise GoogleSubscriptionAuthError("Google sign-in changed. Retry the request.")
        if rejected is None and rec["expires_at"] > time.time() + 300:
            return rec["access_token"]
        try:
            key = _key(rec["key"])
        except (TypeError, ValueError):
            raise GoogleSubscriptionAuthError(_REAUTH) from None
        client.pop("redirect_uri", None)
        form = {**client, "grant_type": "refresh_token", "refresh_token": rec["refresh_token"]}
        try:
            rotated = _token(form, key, rec)
        except InvalidGrant:
            with _commit(root):
                if rec == _current(root, registration(root)):
                    grant_path(root).unlink(missing_ok=True)
            raise
        with _commit(root):
            if rec != _current(root, registration(root)):
                raise GoogleSubscriptionAuthError("Google sign-in changed during refresh. Retry the request.")
            save_google_ultra_credentials(rotated, grant_path(root))
        return rotated["access_token"]


def reset_timestamp(value: object) -> float | None:
    """Accept only future, timezone-aware Google reset timestamps."""
    from datetime import datetime

    if isinstance(value, str):
        try:
            reset = datetime.fromisoformat(value)
            if reset.tzinfo and reset.timestamp() > time.time():
                return reset.timestamp()
        except (ValueError, OverflowError, OSError):
            logging.getLogger(__name__).debug("Ignoring invalid Ultra reset timestamp")
    return None


def method_missing(error: dict) -> bool:
    return error.get("status") == "NOT_FOUND" and error.get("message") == "Method not found."


def plan_status(root: Path | None) -> str:
    """Local evidence for this grant. Quota and inference are independent methods."""
    record = _current(root, registration(root)) if root else {}
    if not record:
        return "signed_out"
    if record.get("chat_access") == "missing":
        return "chat_missing"
    if record.get("quota_missing"):
        return "quota_missing" if record.get("chat_access") == "verified" else "unverified_missing"
    return "verified" if record.get("chat_access") == "verified" else "unverified"


def record_chat_access(root: Path, token: str, *, verified: bool) -> None:
    """Never let a late stream update a different login or fail an otherwise valid reply."""
    value = "verified" if verified else "missing"
    try:
        with _commit(root):
            record = _current(root, registration(root))
            if record.get("access_token") == token and record.get("chat_access") != value:
                save_google_ultra_credentials({**record, "chat_access": value}, grant_path(root))
    except (OSError, GoogleSubscriptionAuthError):
        logging.getLogger(__name__).warning("Could not save Google Ultra availability")


def _read_balance(token: str) -> tuple[int, dict, bool]:
    """Read only this grant's allowance. No inference or credential rotation."""
    try:
        response = httpx.get("https://generativelanguage.googleapis.com/v1alpha:getUsagePerUserQuota",
                             headers={"Authorization": "Bearer " + token, "User-Agent": USER_AGENT},
                             timeout=5, trust_env=False, follow_redirects=False)
        if response.status_code != 200:
            missing = False
            if response.status_code == 404 and len(response.content) <= 65536:
                obj = response.json()
                error = obj.get("error") if isinstance(obj, dict) else None
                missing = isinstance(error, dict) and method_missing(error)
            return response.status_code, {}, missing
        data = response.json()
        if not isinstance(data, dict):
            return 200, {}, False
        pct = data.get("remainingPercentage")
        if type(pct) not in (int, float) or not 0 <= pct <= 100:
            return 200, {}, False
        usage = {"remaining_percent": pct, "checked_at": time.time()}
        if reset := reset_timestamp(data.get("resetTime")):
            usage["resets_at_epoch"] = reset
        return 200, usage, False
    except (httpx.HTTPError, ValueError, TypeError, OverflowError):
        return 0, {}, False


def fetch_balance(token: str) -> tuple[int, dict]:
    status, usage, _ = _read_balance(token)
    return status, usage


def check_balance_phase(root: Path) -> str:
    """Explicit recheck only. A missing method is distinct from zero allowance."""
    token = access_token(root)
    status, usage, missing = _read_balance(token)
    if status == 401:
        token = access_token(root, rejected=token)
        _, usage, missing = _read_balance(token)
    if missing or usage:
        with _commit(root):
            record = _current(root, registration(root))
            if record.get("access_token") != token:
                return "unknown"
            if missing:
                record["quota_missing"] = True
                if not isinstance(record.get("usage"), dict) or record["usage"].get("remaining_percent") != 0:
                    record.pop("usage", None)
            else:
                record.pop("quota_missing", None)
                # Permit one new user-initiated attempt after access changes.
                if record.get("chat_access") == "missing":
                    record.pop("chat_access")
                record["usage"] = usage
            save_google_ultra_credentials(record, grant_path(root))
        return "method_missing" if missing else "updated"
    return "unknown"


def check_balance(root: Path) -> bool:
    return check_balance_phase(root) == "updated"


def save_balance(root: Path, token: str, usage: dict) -> bool:
    """A late response must never pause a replacement Google login."""
    with _commit(root):
        record = _current(root, registration(root))
        if record.get("access_token") != token:
            return False
        save_google_ultra_credentials({**record, "usage": usage}, grant_path(root))
    return True


def balance(root: Path | None, *, token: str | None = None) -> dict:
    if root is None:
        return {}
    record = _current(root, registration(root))
    if token is not None and token != record.get("access_token"):
        return {}
    data = record.get("usage")
    if not isinstance(data, dict) or type(data.get("checked_at")) not in (int, float):
        return {}
    pct = data.get("remaining_percent")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct <= 100:
        return {}
    now = time.time()
    reset = data.get("resets_at_epoch")
    if type(reset) not in (float, int):
        reset = None
    # Persist a confirmed empty pool across turns and restarts. A known reset
    # invalidates the old zero immediately, even inside the normal five-minute cache.
    if reset is not None and reset <= now:
        return {}
    if pct != 0 and not 0 <= now - data["checked_at"] < 300:
        return {}
    result = {"remaining_percent": pct}
    if reset is not None:
        result["resets_at_epoch"] = reset
    return result
