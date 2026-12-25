import asyncio
import secrets

from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import standard_portal as portal


def test_standard_boundary(tmp_path, monkeypatch):
    bundle = tmp_path / "standard-bundle"
    bundle.mkdir()
    (bundle / "standard.html").write_text("<!doctype html><title>Standard</title>", encoding="utf-8")
    monkeypatch.setenv("STANDARD_NEXUS_DIR", str(bundle))

    async def check():
        origin = "https://example.test:8446"
        creds = {name: secrets.token_urlsafe(20) for name in ("alpha", "beta")}
        for name, password in creds.items():
            portal.add(tmp_path, name, password)
        async with TestClient(TestServer(portal.app(tmp_path, origin))) as c:

            async def post(path, token="", **data):
                return await c.post(
                    path,
                    json=data,
                    headers={"Origin": origin, "Authorization": "Bearer " + token},
                )

            assert (await post("/state")).status == 401
            assert (await c.post("/login", json={})).status == 403
            assert (
                await post("/login", username="alpha", password=creds["beta"])
            ).status == 401

            async def login(name):
                result = await (
                    await post("/login", username=name, password=creds[name])
                ).json()
                assert result["role"] == "standard"
                return result["token"]

            a, b = await login("alpha"), await login("beta")
            assert (await post("/memory", a, memory="first only")).status == 200
            assert (await (await post("/state", a)).json())["memory"] == "first only"
            assert (await (await post("/state", b)).json())["memory"] == ""
            assert (await post("/state", b, username="alpha")).status == 400
            created = await post("/new", a)
            assert created.status == 200
            key = (await created.json())["id"]
            assert (await post("/state", b, id=key)).status == 404
            assert (await post("/chat", b, id=key, message="hello")).status == 404
            assert (await post("/state", a, id=key)).status == 200
            assert key not in await (await post("/threads", b)).text()
            assert key in await (await post("/threads", a)).text()
            for path in ("/v1/tools", "/api/terminal", "/admin", "/v1/sessions", "/ws"):
                assert (
                    await c.get(path, headers={"Authorization": "Bearer " + a})
                ).status == 404
            assert (await c.get("/")).status == 200
            assert (
                await post("/password", b, password=secrets.token_urlsafe(20))
            ).status == 200
            assert (await post("/state", b)).status == 401
            assert (await post("/logout", a)).status == 200
            assert (await post("/state", a)).status == 401

    asyncio.run(check())
