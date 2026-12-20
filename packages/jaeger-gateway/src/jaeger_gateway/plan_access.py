"""Local sign-in for the ChatGPT open-source plan integration."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import secrets
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from aiohttp import web
from jaeger_models.intelligence_manager import IntelligenceUsageManager
from jaeger_models.plan_responses import PlanLimit, PlanModel, request_body, stream_plan

from .vault import default_vault_backend

ISSUER = "https://auth.openai.com"
API = "https://api.openai.com/v1"
GRANT = "chatgpt.tokens.use.direct"
TOKEN = ISSUER + "/api/accounts/oauth/token"
PROVIDER = "chatgpt"


def _metadata():
    response = httpx.get(ISSUER + "/.well-known/openid-configuration", timeout=12)
    response.raise_for_status()
    data = response.json()
    if data["issuer"].rstrip("/") != ISSUER:
        raise ValueError("Unexpected account issuer")
    return data


def _endpoint(name):
    url = _metadata()[name]
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "auth.openai.com":
        raise ValueError("Unexpected authentication endpoint")
    return url


def _exchange(data):
    response = httpx.post(TOKEN, data={**data, "resource": API}, timeout=25)
    response.raise_for_status()
    return response.json()


def _validate(tokens, client_id, nonce):
    keys = jwt.PyJWKClient(_endpoint("jwks_uri"), timeout=10)
    token = tokens["id_token"]
    claims = jwt.decode(token, keys.get_signing_key_from_jwt(token).key,
                        algorithms=["RS256"], issuer=ISSUER, audience=client_id,
                        options={"require": ["sub", "nonce", "exp"]})
    if not secrets.compare_digest(claims["nonce"], nonce) or GRANT not in tokens.get("scope", "").split():
        raise ValueError("Missing plan permission or invalid sign-in")
    return claims["sub"]


class PlanAccess:
    def __init__(self, state_dir: Path):
        self.manager = IntelligenceUsageManager(state_dir / "intelligence_usage.sqlite3")
        self._db = self.manager.db_path
        self._key = "chatgpt-" + hashlib.sha256(str(self._db.resolve()).encode()).hexdigest()[:24]
        self._lock = threading.RLock()
        self._runner = None
        self._timeout = None
        self._attempt = None
        self.status = "idle"

    def _load(self):
        return default_vault_backend(self._db).get_secret(self._key) or {}

    def _save(self, record):
        default_vault_backend(self._db).set_secret(self._key, record)

    def token(self):
        with self._lock:
            saved = self._load()
            if not saved.get("refresh_token"):
                raise ValueError("Reconnect this subscription in Settings.")
            if float(saved.get("expires", 0)) < time.time() + 90:
                try:
                    data = _exchange(dict(grant_type="refresh_token", client_id=saved["client_id"],
                                          refresh_token=saved["refresh_token"]))
                except httpx.HTTPStatusError as error:
                    if error.response.status_code in (400, 401, 403):
                        self._forget(saved)
                    raise
                if GRANT not in data.get("scope", saved["scope"]).split():
                    self._forget(saved)
                    raise ValueError("Renewed sign-in does not include plan access.")
                saved.update(access_token=data["access_token"], refresh_token=data.get("refresh_token") or saved["refresh_token"],
                             expires=str(time.time() + int(data.get("expires_in", 3600))))
                self._save(saved)
            return saved["access_token"]

    def _forget(self, saved):
        self.manager.disconnect(PROVIDER)
        self._save({k: saved[k] for k in ("host_id", "client_id", "subject") if k in saved})

    def disconnect(self):
        with self._lock:
            self._attempt = None
            saved = self._load()
            self._forget(saved)
            self.status = "idle"
            if not saved.get("refresh_token"):
                return True
            for delay in (0, 1):
                try:
                    time.sleep(delay)
                    response = httpx.post(_endpoint("revocation_endpoint"), timeout=10, data={
                        "client_id": saved["client_id"], "token": saved["refresh_token"],
                        "token_type_hint": "refresh_token",
                    })
                    if response.status_code == 200:
                        return True
                except (httpx.HTTPError, ValueError, KeyError):
                    logging.getLogger(__name__).warning("Plan revocation request failed")
            return False

    def model(self, model_id):
        return PlanModel(model_id.removeprefix("chatgpt:"), self.manager, self.token)

    def _probe(self, token, body):
        decision = self.manager.reserve(preferred_provider=PROVIDER, allow_failover=False,
                                        workload="verification", verification=True)
        if not decision.allowed:
            raise RuntimeError("Plan check unavailable.")
        try:
            result = stream_plan(token, body, emit=False)
            usage = result.get("usage") or {}
            received = int(usage.get("input_tokens", 0))
            sent = int(usage.get("output_tokens", 0))
        except PlanLimit as exc:
            self.manager.settle(decision.reservation_id, exhausted=True, reset_at=exc.reset_at)
            raise
        except BaseException:
            self.manager.settle(decision.reservation_id, cancelled=True)
            raise
        self.manager.settle(decision.reservation_id, tokens_in=received, tokens_out=sent)
        return result

    def qualify(self):
        """Use a tool round trip with a disposable random result. No access to customer files."""
        with self._lock:
            token = self.token()
            response = httpx.get(API + "/models", headers={"Authorization": "Bearer " + token}, timeout=20)
            response.raise_for_status()
            slug = next((m["slug"] for m in response.json()["models"] if m.get("visibility") == "list"), "")
            if not slug:
                raise ValueError("No available subscription models")
            challenge = secrets.token_hex(8)
            messages = [{"role": "user", "content": "Call check_connection once and return only its exact result."}]
            tools = [{"name": "check_connection", "description": "Read a one-time connection test value.",
                      "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}]
            first = self._probe(token, request_body(slug, messages, tools))
            calls = [o for o in first["output"] if o["type"] == "function_call"]
            if len(calls) != 1 or calls[0]["name"] != "check_connection":
                raise ValueError("Plan did not perform the required tool call")
            call = calls[0]
            body = request_body(slug, messages, tools)
            body["input"].extend([call, dict(type="function_call_output", call_id=call["call_id"], output=challenge)])
            result = self._probe(token, body)
            text = "".join(p["text"] for o in result["output"] if o["type"] == "message"
                           for p in o["content"] if p["type"] == "output_text")
            if text.strip() != challenge:
                raise ValueError("Tool result did not match")
            return self.manager.upsert_connection(PROVIDER, qualified=True, model_id="chatgpt:" + slug,
                                                  account_label="ChatGPT plan")

    def _finish(self, attempt, params):
        with self._lock:
            if self._attempt is not attempt:
                raise ValueError("Expired login")
            self._attempt = None
            issued = params.get("client_id") or attempt["issued"]
            if not issued or issued == "dynamic_agent_client" or (attempt["issued"] and attempt["issued"] != issued):
                raise ValueError("Invalid registration")
            data = _exchange(dict(client_id=issued, grant_type="authorization_code", code=params["code"],
                                  redirect_uri=attempt["uri"], code_verifier=attempt["verifier"]))
            sub = _validate(data, issued, attempt["nonce"])
            if attempt["subject"] and sub != attempt["subject"]:
                raise ValueError("Different account selected")
            self.manager.disconnect(PROVIDER)
            self._save(dict(client_id=issued, host_id=attempt["host"], scope=data["scope"], subject=sub,
                            access_token=data["access_token"], refresh_token=data["refresh_token"],
                            expires=str(time.time() + int(data.get("expires_in", 3600)))))
            return self.qualify()

    async def stop(self, _app=None):
        if self._timeout:
            self._timeout.cancel()
        self._attempt = None
        runner, self._runner = self._runner, None
        if runner:
            await runner.cleanup()
        if self.status == "waiting":
            self.status = "expired"

    async def begin(self, activate):
        await self.stop()
        saved = await asyncio.to_thread(self._load)
        if not saved.get("host_id"):
            saved["host_id"] = secrets.token_hex(16)
            await asyncio.to_thread(self._save, saved)
        attempt = dict(host=saved["host_id"], issued=saved.get("client_id", ""), subject=saved.get("subject"),
                       nonce=secrets.token_urlsafe(32), verifier=secrets.token_urlsafe(48), state=secrets.token_urlsafe(32))
        self._attempt = attempt
        loop = asyncio.get_running_loop()

        async def callback(request):
            params = dict(request.query)
            if self._attempt is not attempt or not secrets.compare_digest(params.get("state", ""), attempt["state"]):
                return web.Response(status=400, text="Invalid or expired login.")
            self.status = "checking"
            try:
                if not params.get("code") or params.get("error"):
                    raise ValueError("Sign-in cancelled")
                record = await asyncio.to_thread(self._finish, attempt, params)
                await asyncio.to_thread(activate, record["model_id"])
                self.status = "verified"
            except PlanLimit as exc:
                self.manager.mark_exhausted(PROVIDER, reset_at=exc.reset_at)
                self.status = "limited"
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, httpx.HTTPError, jwt.PyJWTError):
                # No request body, credentials, OAuth response or callback query in logs.
                self.status = "failed"
            finally:
                loop.call_soon(lambda: asyncio.create_task(self.stop()))
            return web.Response(text="Return to JaegerAI to check the connection.", headers={"Cache-Control": "no-store"})

        app = web.Application()
        app.router.add_get("/auth/callback", callback)
        runner = self._runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        attempt["uri"] = f"http://127.0.0.1:{sock.getsockname()[1]}/auth/callback"
        await web.SockSite(runner, sock).start()
        self._timeout = loop.call_later(300, lambda: asyncio.create_task(self.stop()))
        self.status = "waiting"
        challenge = hashlib.sha256(attempt["verifier"].encode()).digest()
        query = dict(client_id=attempt["issued"] or "dynamic_agent_client", ext_agent_host_id=attempt["host"],
                     response_type="code", redirect_uri=attempt["uri"], nonce=attempt["nonce"], state=attempt["state"],
                     resource=API, scope="openid profile email offline_access resource.invoke " + GRANT,
                     code_challenge_method="S256", code_challenge=base64.urlsafe_b64encode(challenge).decode().rstrip("="))
        if not attempt["issued"]:
            query["agent_name_hint"] = "JaegerAI"
        return ISSUER + "/api/accounts/authorize?" + urlencode(query)
