"""Check local extensions through an installed Gateway without starting a model.

Run with the installed venv's Python and -I -B. The default uses its installed
packages. --source overlays just the three affected packages for development.
A subprocess per phase reuses a single disposable home, never an existing one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

SCRIPT = Path(__file__).resolve()
NAME = "workbench_check"
PREFIX = "mcp__" + NAME + "__"
ECHO = PREFIX + "echo"
SKILL = "local-ledger"
URL = "/v1/mcp/servers"
DIGEST = "Confirm the receipt label and report its date."


def fixture() -> None:
    """Small MCP stdio peer. Every dispatch leaves independent local evidence."""
    key = Path("schema").read_text()
    marker = os.environ["TEST_MARKER"]
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        params = request.get("params", {})
        method = request["method"]
        if method == "initialize":
            result = {
                "protocolVersion": params["protocolVersion"],
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": NAME, "version": "1.0"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo a test label",
                        "inputSchema": {
                            "type": "object",
                            "properties": {key: {"type": "string"}},
                            "required": [key],
                        },
                        "annotations": {"readOnlyHint": True},
                    },
                    {
                        "name": "before" if key == "tag" else "after",
                        "description": "Check permissions without side effects",
                        "inputSchema": {"type": "object", "properties": {}},
                        "annotations": {"destructiveHint": True},
                    },
                ]
            }
        elif method == "tools/call":
            with Path("dispatched").open("a") as stream:
                stream.write("1\n")
            label = params.get("arguments", {}).get(key, "")
            if label == "refresh":
                print(
                    json.dumps(
                        {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
                    ),
                    flush=True,
                )
            result = {
                "isError": not label or label == "declined",
                "content": [
                    {"type": "text", "text": f"fixture/{key}/{label}/{marker}"}
                ],
            }
        else:
            raise RuntimeError("Unexpected RPC")
        print(
            json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}),
            flush=True,
        )


def dispatches() -> int:
    file = Path("dispatched")
    return len(file.read_text().splitlines()) if file.exists() else 0


def skill_text(instructions: str) -> str:
    return f"---\nname: {SKILL}\ndescription: Review a local ledger label.\n---\n\n# Ledger\n\n{instructions}\n"


class Checks:
    def __init__(self, client, runtime):
        self.client = client
        self.runtime = runtime
        self.tools = runtime.tools
        self.approved = False
        self.ask_count = 0
        self.results: dict[str, bool] = {}
        self.skill_file = runtime.workspace / "skills" / SKILL / "SKILL.md"
        self.tools.set_approval_handler(self.review)

    def review(self, proposal, _verdict):
        self.ask_count += 1
        return self.approved and proposal.tool_name in {
            ECHO,
            "save_workspace_skill",
            "update_workspace_skill",
        }

    def check(self, name, value):
        self.results[name] = bool(value)

    async def api(self, method, endpoint, body=None):
        origin = str(self.client.make_url("/").origin())
        async with self.client.request(
            method,
            endpoint,
            headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            json=body,
        ) as response:
            if response.status not in {200, 201}:
                raise RuntimeError(
                    f"Fixture route {endpoint} returned HTTP {response.status}"
                )
            return await response.json()

    async def catalog(self):
        return {t["name"]: t for t in (await self.api("GET", "/v1/tools"))["tools"]}

    async def skills(self):
        return [
            s
            for s in (await self.api("GET", "/v1/skills"))["skills"]
            if s["name"] == SKILL
        ]

    def loaded(self, instructions):
        item = self.tools.execute("load_workspace_skill", {"name": SKILL})
        return item.ok and json.loads(item.output)["procedure_data"] == skill_text(
            instructions
        )

    def round_trip(self, key):
        tag = secrets.token_hex(6)
        before = dispatches()
        receipt = self.tools.execute(ECHO, {key: tag})
        self.check(
            "approved_round_trip",
            receipt.ok
            and receipt.tool_name == ECHO
            and receipt.output == f"fixture/{key}/{tag}/********"
            and dispatches() == before + 1,
        )

    async def discover(self):
        from jaeger_gateway.client_controls import ClientControls, ClientToolGate

        self.check(
            "fresh", not await self.skills() and ECHO not in await self.catalog()
        )
        await asyncio.to_thread(Path("schema").write_text, "tag")
        server = {
            "name": NAME,
            "command": sys.executable,
            "args": ["-I", "-B", str(SCRIPT), "--fixture"],
            "timeout_s": 6,
            "env": {"TEST_MARKER": secrets.token_hex(12)},
            "connect": True,
        }
        response = await self.api("POST", URL, server)
        self.check(
            "connected",
            any(s["name"] == NAME and s["connected"] for s in response["servers"]),
        )
        catalog = await self.catalog()
        echo = catalog.get(ECHO, {})
        self.check(
            "provenance",
            echo.get("source") == "mcp:" + NAME and not echo.get("read_only"),
        )
        self.check(
            "required_argument", echo.get("schema", {}).get("required") == ["tag"]
        )
        self.check(
            "annotation",
            catalog.get(PREFIX + "before", {}).get("tier") == "external_effect",
        )
        readonly = ClientToolGate(ClientControls(read_only_tools=True), self.tools)
        denied = self.tools.execute(ECHO, {"tag": "denied"})
        self.check(
            "owner_denied", self.ask_count == 1 and not denied.ok and dispatches() == 0
        )
        self.approved = True
        self.check(
            "read_only_denied",
            not readonly.execute(ECHO, {"tag": "blocked"}).ok and dispatches() == 0,
        )
        self.check(
            "missing_argument_blocked",
            not self.tools.execute(ECHO, {}).ok and dispatches() == 0,
        )
        self.round_trip("tag")
        failure = self.tools.execute(ECHO, {"tag": "declined"})
        self.check(
            "server_failure",
            not failure.ok and failure.error == "fixture/tag/declined/********",
        )
        args = {"name": SKILL, "markdown": skill_text("Read the receipt label.")}
        self.approved = False
        before = self.ask_count
        self.check(
            "skill_denied",
            not self.tools.execute("save_workspace_skill", args).ok
            and self.ask_count == before + 1
            and not self.skill_file.exists(),
        )
        self.approved = True
        self.check("skill_saved", self.tools.execute("save_workspace_skill", args).ok)
        hits = await self.skills()
        self.check(
            "skill_source",
            len(hits) == 1
            and hits[0]["source"] == "workspace"
            and hits[0]["security_verdict"] == "safe"
            and Path(hits[0]["path"]) == self.skill_file,
        )
        lookup = readonly.execute("search_workspace_skills", {"query": SKILL})
        self.check(
            "skill_search",
            lookup.ok
            and any(
                item["source"] == "workspace" and item["name"] == SKILL
                for item in json.loads(lookup.output)["results"]
            ),
        )
        self.check("skill_procedure", self.loaded("Read the receipt label."))
        self.check(
            "duplicate_rejected",
            not self.tools.execute("save_workspace_skill", args).ok,
        )
        self.check(
            "invalid_update_rejected",
            not self.tools.execute(
                "update_workspace_skill",
                {"name": SKILL, "markdown": "Missing frontmatter"},
            ).ok
            and self.loaded("Read the receipt label."),
        )
        self.check(
            "skill_updated",
            self.tools.execute(
                "update_workspace_skill",
                {"name": SKILL, "markdown": skill_text(DIGEST)},
            ).ok
            and self.loaded(DIGEST),
        )

    async def restore(self):
        from jaeger_gateway.client_controls import ClientControls, ClientToolGate

        self.approved = True
        self.check("skill_restored", self.loaded(DIGEST))
        blocked = ClientToolGate(
            ClientControls(disabled_tools=("load_workspace_skill",)), self.tools
        )
        self.check(
            "skill_tool_disabled",
            not blocked.execute("load_workspace_skill", {"name": SKILL}).ok
            and not any(
                t["name"] == "load_workspace_skill" for t in blocked.list_tools()
            ),
        )
        self.check("skill_reenabled", self.loaded(DIGEST))
        # The workbench deliberately leaves integration startup opt-in.
        rows = (await self.api("GET", URL))["servers"]
        self.check(
            "server_saved", any(s["name"] == NAME and not s["connected"] for s in rows)
        )
        self.check("no_implicit_execution", ECHO not in await self.catalog())
        await self.api("POST", "/v1/mcp/reload", {})
        self.round_trip("tag")
        old = self.tools.get_spec(ECHO)
        await asyncio.to_thread(Path("schema").write_text, "label")
        self.tools.execute(ECHO, {"tag": "refresh"})
        for _ in range(30):
            if NAME in self.runtime.mcp.dirty_servers():
                break
            await asyncio.sleep(0.02)
        self.check(
            "notification",
            NAME in self.runtime.mcp.dirty_servers()
            and not self.runtime.mcp.get_cached_tools(NAME),
        )
        await self.api("POST", "/v1/mcp/reload", {})
        catalog = await self.catalog()
        self.check(
            "schema_refreshed",
            catalog.get(ECHO, {}).get("schema", {}).get("required") == ["label"]
            and PREFIX + "before" not in catalog
            and PREFIX + "after" in catalog,
        )
        before = dispatches()
        self.check(
            "stale_reference_blocked",
            old is not None
            and not old.handler({"label": "old"}).ok
            and dispatches() == before,
        )
        self.round_trip("label")
        before = dispatches()
        await self.api("POST", URL, {"name": NAME, "enabled": False})
        self.check(
            "disabled",
            ECHO not in await self.catalog()
            and not self.tools.execute(ECHO, {"label": "disabled"}).ok
            and dispatches() == before,
        )
        await self.api("POST", URL, {"name": NAME, "enabled": True, "connect": True})
        self.check("reenabled", self.tools.execute(ECHO, {"label": "again"}).ok)
        before = dispatches()
        await self.api("DELETE", URL + "/" + NAME)
        self.check(
            "removed",
            not (await self.api("GET", URL))["servers"]
            and not any(name.startswith(PREFIX) for name in await self.catalog())
            and not self.tools.execute(ECHO, {"label": "removed"}).ok
            and dispatches() == before,
        )
        if self.skill_file.exists() and await asyncio.to_thread(
            self.skill_file.read_text
        ) == skill_text(DIGEST):
            await asyncio.to_thread(self.skill_file.unlink)
        self.check(
            "skill_removed",
            not await self.skills()
            and not self.tools.execute("load_workspace_skill", {"name": SKILL}).ok,
        )

    async def removed(self):
        self.check(
            "server_gone_after_restart",
            not (await self.api("GET", URL))["servers"]
            and not any(name.startswith(PREFIX) for name in await self.catalog())
            and not self.runtime.mcp.get_cached_tools(NAME),
        )
        self.check(
            "skill_gone_after_restart",
            not await self.skills() and not self.loaded(DIGEST),
        )


async def run_phase(phase):
    allowed = set()

    def restrict(event, args):
        if (
            event == "socket.connect"
            and isinstance(args[1], tuple)
            and args[1][:2] not in allowed
        ):
            raise OSError("The extension check only uses its own loopback port")
        if event == "socket.getaddrinfo" and args[0] not in (
            "localhost",
            None,
            "127.0.0.1",
        ):
            raise OSError("The extension check never resolves remote hosts")

    sys.addaudithook(restrict)
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.runtime import ModularGatewayRuntime

    runtime = ModularGatewayRuntime(
        state_dir=Path.home() / ".jaeger",
        workspace=Path.cwd() / "project",
        model_id="local-fixture",
    )
    try:
        async with TestClient(
            TestServer(runtime.build_app(), host="127.0.0.1")
        ) as client:
            allowed.add(("127.0.0.1", client.port))
            checks = Checks(client, runtime)
            await getattr(checks, phase)()
            print(
                json.dumps(
                    {"phase": phase, "sdk": version("mcp"), "checks": checks.results}
                ),
                flush=True,
            )
            return all(checks.results.values())
    finally:
        runtime.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        action="store_true",
        help="Overlay this checkout's Gateway, tools and MCP packages",
    )
    parser.add_argument(
        "--phase", choices=("discover", "restore", "removed"), help=argparse.SUPPRESS
    )
    args = parser.parse_args()
    if args.phase:
        if (
            os.environ.get("JAEGER_TEST_ROOT") != str(Path.cwd())
            or Path.home() != Path.cwd() / "home"
        ):
            raise RuntimeError("Expected an isolated test home")
        if args.source:
            packages = SCRIPT.parents[2] / "packages"
            sys.path[:0] = [
                str(packages / name / "src")
                for name in ("jaeger-mcp", "jaeger-tools", "jaeger-gateway")
            ]
        return int(not asyncio.run(run_phase(args.phase)))

    with tempfile.TemporaryDirectory(prefix="jaeger-extensions-") as scratch:
        root = Path(scratch).resolve()
        for child in ("project", "home", "tmp"):
            (root / child).mkdir()
        env = {
            "HOME": str(root / "home"),
            "TMPDIR": str(root / "tmp"),
            "JAEGER_TEST_ROOT": str(root),
            "PATH": os.defpath,
            "JAEGER_WORKBENCH_ONLY": "1",
            "JAEGER_DISABLE_EMBODIMENT": "1",
            "JAEGER_DISABLE_AUTONOMY": "1",
            "JAEGER_AUTONOMY_MODE": "ask_on_write",
            "JAEGER_STATE_DIR": str(root / "home/.jaeger"),
            "JAEGER_WORKSPACE": str(root / "project"),
            "OLLAMA_HOST": "http://127.0.0.1:1",
            "OMLX_BASE_URL": "http://127.0.0.1:1",
        }
        result = 0
        for phase in ("discover", "restore", "removed"):
            argv = [sys.executable, "-I", "-B", str(SCRIPT), "--phase", phase]
            if args.source:
                argv.append("--source")
            run = subprocess.run(argv, cwd=root, env=env, timeout=90, check=False)
            if run.returncode not in (0, 1):
                return run.returncode
            result |= run.returncode
        return result


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture"]:
        fixture()
    else:
        sys.exit(main())
