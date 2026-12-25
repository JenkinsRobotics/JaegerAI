"""Exercise the member auth router entirely in memory (no listening sockets)."""
import asyncio
import json
import re
import secrets
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from aiohttp import StreamReader, web
from aiohttp.base_protocol import BaseProtocol
from aiohttp.test_utils import make_mocked_request

from jaeger_gateway import standard_auth

# RFC 7636 Appendix B
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
PARAMS = {"redirect_uri": "http://127.0.0.1:9876/cb?keep=yes", "state": "a+b &?",
          "code_challenge_method": "S256",
          "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"}
AUTHORIZE = "/auth/native/authorize?"
FINISH = "/auth/native/finish"
TOKEN = "/auth/native/token"
REFRESH = "/auth/native/refresh"
ORIGIN = "https://members.example.test"
CREDENTIALS = {"username": "alex", "password": " example "}


class StandardAuthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sessions = {}
        self.app = web.Application()
        self.auth = standard_auth.register(self.app, ORIGIN, self.login, self.resolve,
                                           lambda key: self.sessions.pop(key, None))
        self.app.freeze()

    async def login(self, username, password):
        if username == "limited":
            raise web.HTTPTooManyRequests(headers={"Retry-After": "60"})
        if dict(username=username, password=password) != CREDENTIALS:
            raise web.HTTPUnauthorized()
        token = secrets.token_urlsafe(32)
        self.sessions[token] = username
        return token

    def resolve(self, key):
        if key not in self.sessions:
            raise web.HTTPUnauthorized()
        return self.sessions[key]

    async def call(self, path, body=None, *, form=False, headers=None):
        fields = dict(headers or {})
        if body is not None:
            fields["Content-Type"] = ("application/x-www-form-urlencoded" if form else "application/json")
        loop = asyncio.get_running_loop()
        payload = StreamReader(BaseProtocol(loop), 65536, loop=loop)
        if body is not None:
            payload.feed_data(body if isinstance(body, bytes) else (
                urlencode(body) if form else json.dumps(body)).encode())
        payload.feed_eof()
        request = make_mocked_request("GET" if body is None else "POST", path, fields,
                                      app=self.app, payload=payload)
        route = await self.app.router.resolve(request)
        try:
            return await route.handler(request)
        except web.HTTPException as exc:
            return exc

    async def test_discovery_and_route_ownership(self):
        status = json.loads((await self.call("/api/status")).text)
        self.assertEqual(status["auth_flows"], ["cookie", "native_pkce"])
        self.assertEqual(status["auth_providers"], ["basic"])
        self.assertTrue(status["auth_required"])
        self.assertTrue(status["install_id"])
        health = json.loads((await self.call("/api/health")).text)
        self.assertEqual(health["version"], status["version"])
        providers = json.loads((await self.call("/api/auth/providers")).text)
        self.assertTrue(providers["providers"][0]["supports_password"])
        self.assertIn((await self.call("/login", {})).status, (404, 405))
        self.assertEqual((await self.call("/api/auth/ws-ticket", {})).status, 404)

    async def test_password_cookie_bearer_status_logout(self):
        response = await self.call("/auth/password-login", dict(CREDENTIALS, next="/chat"))
        self.assertEqual(response.status, 200)
        body = json.loads(response.text)
        self.assertEqual(body["next"], "/chat")
        self.assertEqual(body["token_type"], "Bearer")
        token = body["access_token"]
        cookie, = response.cookies.values()
        self.assertNotEqual(cookie.key, "jaeger_hermes_session")
        self.assertTrue(cookie["httponly"] and cookie["secure"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(int(cookie["max-age"]), 43200)
        self.assertEqual(cookie.value, token)
        jar = {"Cookie": f"{cookie.key}={token}"}
        bearer = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.auth(make_mocked_request("GET", "/", jar)), "alex")
        for headers in [jar, bearer]:
            user = json.loads((await self.call("/api/auth/me", headers=headers)).text)
            self.assertEqual(user["user_id"], "basic:alex")
            self.assertEqual(user["expires_at"], body["expires_at"])
            status = await self.call("/auth/status", headers=headers)
            self.assertEqual(json.loads(status.text), {"authenticated": True, "user": user})
        for bad in [{"Cookie": f"jaeger_hermes_session={token}"},
                    dict(jar, Authorization="Bearer invalid"), {}]:
            with self.assertRaises(web.HTTPUnauthorized):
                self.auth(make_mocked_request("GET", "/", bad))
        out = await self.call("/auth/logout", {}, headers=jar)
        self.assertEqual(out.headers["Location"], "/login")
        self.assertEqual(int(out.cookies[cookie.key]["max-age"]), 0)
        self.assertNotIn(token, self.sessions)
        self.assertEqual((await self.call("/api/auth/me", headers=bearer)).status, 401)
        self.assertEqual((await self.call("/auth/status", headers=jar)).status, 302)

    async def test_browser_login_and_origin(self):
        for query, expected in [("", 422), ("?provider=unknown", 404), ("?provider=basic", 302)]:
            self.assertEqual((await self.call("/auth/login" + query)).status, expected)
        self.assertEqual((await self.call("/auth/callback")).headers["Location"], "/login")
        page = await self.call("/login")
        self.assertIn("/auth/password-login", page.text)
        self.assertNotIn("<script>", page.text)
        self.assertIn("form-action 'self'", page.headers["Content-Security-Policy"])
        for origin in ("null", "https://untrusted.test", ORIGIN + ".evil"):
            for path in ("/auth/password-login", "/auth/logout"):
                self.assertEqual((await self.call(path, CREDENTIALS, headers={"Origin": origin})).status, 403)
        self.assertFalse(self.sessions)
        result = await self.call("/auth/password-login", CREDENTIALS, form=True, headers={"Origin": ORIGIN})
        self.assertEqual(result.headers["Location"], "/")
        self.assertTrue(result.cookies)

    async def test_rejected_and_malformed_logins(self):
        for body, expected in [(b"{", 400), ([], 400), ({"username": []}, 400),
                               (dict(CREDENTIALS, password="x"), 401),
                               (dict(CREDENTIALS, username="limited"), 429), (b"x" * 65537, 413)]:
            response = await self.call("/auth/password-login", body)
            self.assertEqual(response.status, expected)
            self.assertFalse(response.cookies)
        self.assertFalse(self.sessions)

    async def broker(self):
        page = await self.call(AUTHORIZE + urlencode(PARAMS))
        self.assertEqual(page.status, 200)
        self.assertIn(FINISH, page.text)
        match = re.search(r'name=broker value="([^"]+)"', page.text)
        assert match is not None
        return match[1]

    async def code(self):
        data = dict(CREDENTIALS, broker=await self.broker())
        response = await self.call(FINISH, data, form=True)
        self.assertEqual(response.status, 302)
        callback = urlsplit(response.headers["Location"])
        self.assertEqual(callback.netloc, "127.0.0.1:9876")
        query = parse_qs(callback.query)
        self.assertEqual(query["state"], [PARAMS["state"]])
        self.assertEqual(query["keep"], ["yes"])
        self.assertEqual((await self.call(FINISH, data, form=True)).status, 400)
        return {"code": query["code"][0], "code_verifier": VERIFIER}

    async def test_native_authorize_and_finish(self):
        for uri in ["https://127.0.0.1/cb", "http://localhost/", "http://[:***@other.test/",
                    "http://127.0.0.1:70000", "http://127.0.0.1/#bad", "http://127.0.0.1.evil"]:
            path = AUTHORIZE + urlencode(dict(PARAMS, redirect_uri=uri))
            self.assertEqual((await self.call(path)).status, 400)
        plain = AUTHORIZE + urlencode(dict(PARAMS, code_challenge_method="plain"))
        self.assertEqual((await self.call(plain)).status, 400)
        data = dict(CREDENTIALS, broker=await self.broker())
        self.assertEqual((await self.call(FINISH, dict(data, password="bad"), form=True)).status, 401)
        response = await self.call(FINISH, data, form=True, headers={"Origin": "null"})
        self.assertEqual(response.status, 403)
        self.assertEqual((await self.call(FINISH, data, form=True)).status, 302)
        code = await self.code()
        callback = await self.call("/auth/callback?" + urlencode(code))
        self.assertEqual(callback.headers["Location"], "/")

    async def exchange(self):
        code = await self.code()
        response = await self.call(TOKEN, code)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual((await self.call(TOKEN, code)).status, 400)
        body = json.loads(response.text)
        self.assertEqual(body["user_id"], "basic:alex")
        self.assertEqual(body["token_type"], "Bearer")
        return body

    async def test_s256_code_one_shot_and_callback_revocation(self):
        self.assertEqual((await self.call(TOKEN, b"")).status, 422)
        code = await self.code()
        wrong = dict(code, code_verifier="x" * 43)
        self.assertEqual((await self.call(TOKEN, wrong)).status, 400)
        self.assertEqual((await self.call(TOKEN, code)).status, 400)
        self.assertFalse(self.sessions)
        code = await self.code()
        self.sessions.clear()
        self.assertNotEqual((await self.call(TOKEN, code)).status, 200)
        tokens = await self.exchange()
        self.assertNotEqual(tokens["access_token"], tokens["refresh_token"])
        for kind, expected in [("access_token", 200), ("refresh_token", 401)]:
            headers = {"Authorization": "Bearer " + tokens[kind]}
            self.assertEqual((await self.call("/api/auth/me", headers=headers)).status, expected)

    async def test_broker_cap_and_expiry_and_code_expiry(self):
        with patch.object(standard_auth, "_LIMIT", 1), patch.object(standard_auth, "time") as clock:
            clock.return_value = 1000
            data = dict(CREDENTIALS, broker=await self.broker())
            self.assertEqual((await self.call(AUTHORIZE + urlencode(PARAMS))).status, 429)
            clock.return_value += 601
            self.assertEqual((await self.call(FINISH, data, form=True)).status, 400)
            code = await self.code()
            clock.return_value += 121
            self.assertEqual((await self.call(TOKEN, code)).status, 400)
            self.assertFalse(self.sessions)

    async def test_refresh_rotation_and_logout(self):
        tokens = await self.exchange()
        data = {"refresh_token": tokens["refresh_token"]}
        self.assertEqual((await self.call(REFRESH, b"")).status, 422)
        rejected = await self.call(REFRESH, data, headers={"Origin": "https://other.test"})
        self.assertEqual(rejected.status, 403)
        self.assertEqual((await self.call(REFRESH, {"refresh_token": tokens["access_token"]})).status, 401)
        response = await self.call(REFRESH, data)
        self.assertEqual(response.status, 200)
        new = json.loads(response.text)
        self.assertNotEqual(new["access_token"], tokens["access_token"])
        self.assertNotEqual(new["refresh_token"], tokens["refresh_token"])
        self.assertEqual(new["expires_at"], tokens["expires_at"])
        self.assertEqual((await self.call(REFRESH, data)).status, 401)
        old = {"Authorization": "Bearer " + tokens["access_token"]}
        self.assertEqual((await self.call("/api/auth/me", headers=old)).status, 401)
        current = {"Authorization": "Bearer " + new["access_token"]}
        self.assertEqual((await self.call("/api/auth/me", headers=current)).status, 200)
        self.assertEqual((await self.call("/auth/logout", {}, headers=current)).status, 302)
        self.assertFalse(self.sessions)
        self.assertEqual((await self.call(REFRESH, new)).status, 401)

    async def test_revoked_or_expired_sessions_cannot_refresh(self):
        with patch.object(standard_auth, "time") as clock:
            clock.return_value = 1000
            tokens = await self.exchange()
            self.assertEqual(tokens["expires_at"], 1000 + 43200)
            clock.return_value = tokens["expires_at"]
            self.assertEqual((await self.call(REFRESH, tokens)).status, 401)
            self.assertFalse(self.sessions)
            tokens = await self.exchange()
            self.sessions.clear()  # Password change in the backing account store.
            headers = {"Authorization": "Bearer " + tokens["access_token"]}
            self.assertEqual((await self.call("/api/auth/me", headers=headers)).status, 401)
            expired = await self.call(REFRESH, tokens)
            self.assertEqual(expired.status, 401)
            self.assertEqual(json.loads(expired.text)["error"], "session_expired")

    async def test_auth_guard_honors_origin_and_external_sessions(self):
        token = await self.login(**CREDENTIALS)
        bearer = {"Authorization": "Bearer " + token}
        self.assertEqual(self.auth(make_mocked_request("POST", "/", bearer)), "alex")
        with self.assertRaises(web.HTTPUnauthorized):
            self.auth(make_mocked_request("POST", "/", dict(bearer, Origin="https://other.test")))
        self.sessions.clear()
        with self.assertRaises(web.HTTPUnauthorized):
            self.auth(make_mocked_request("GET", "/", bearer))

    async def test_cookie_expiry_next_and_password_change(self):
        with patch.object(standard_auth, "time") as clock:
            clock.return_value = 1000
            result = await self.call("/auth/password-login", dict(CREDENTIALS, next="//other.test"))
            body = json.loads(result.text)
            self.assertEqual(body["next"], "/")
            self.assertEqual(body["expires_at"], 1000 + 43200)
            cookie, = result.cookies.values()
            request = make_mocked_request("GET", "/", {"Cookie": f"{cookie.key}={cookie.value}"})
            clock.return_value = body["expires_at"]
            with self.assertRaises(web.HTTPUnauthorized):
                self.auth(request)
            self.assertFalse(self.sessions)
            result = await self.call("/auth/password-login", CREDENTIALS)
            cookie, = result.cookies.values()
            request = make_mocked_request("GET", "/", {"Cookie": f"{cookie.key}={cookie.value}"})
            self.assertEqual(self.auth(request), "alex")
            self.sessions.clear()
            with self.assertRaises(web.HTTPUnauthorized):
                self.auth(request)
