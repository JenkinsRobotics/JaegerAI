"""Generate an offline reference from a trusted checkout of NousResearch/hermes-agent."""
from __future__ import annotations

import argparse
import ast
import html
import json
from pathlib import Path
import subprocess
import sys

# Names only, transcribed from the self-hosted iOS Direct trace. No IDs or conversation data.
OBSERVED = set("""
client.capabilities commands.catalog config.get connectors.accounts delegation.status display.status
gateway.capabilities groups.capabilities groups.list mcp.servers.list model.options ping process.list
profiles.list projects.list projects.tree rollback.list session.active_list session.close
session.control.read session.events.since session.resume session.usage
""".split())
SCOPED = set("""
commands.catalog config.get connectors.accounts delegation.status display.status groups.capabilities
groups.list mcp.servers.list process.list projects.list projects.tree rollback.list session.control.read session.usage
""".split())
STREAM = {"gateway.ready", "message.delta", "reasoning.delta", "message.complete", "tool.start",
          "tool.complete", "status.update"}
PHONE_HTTP = {
    "GET /": "Plain text setup hint",
    "GET /api/health": "Status alias",
    "GET /api/status": "ok, gateway_running, gateway_state, auth_required, auth_providers[], auth_flows[], backend, version, experimental, install_id",
    "GET /api/auth/providers": "providers[] with name, label, display_name, supports_password",
    "POST /auth/password-login": "provider, username, password → ok, next, access_token, token_type, expires_at + cookie",
    "GET /api/auth/me": "user_id, display_name, provider, email, org_id, expires_at",
    "POST /api/auth/ws-ticket": "ticket, ttl_seconds",
    "WS /api/ws": "Single-use ticket → JSON-RPC 2.0, hermes-gateway-v1",
    "GET /api/profiles": "profiles[], bot_mode_protocol, install_id. See profiles.list",
    "GET /api/profiles/active": "active, current",
    "GET /api/profiles/projects/tree": "projects[], active_id, scoped_session_ids[], errors[]",
    "GET /api/chat/workspaces": "workspaces[], projects[], repos[], default_cwd, home, scan_enabled",
    "GET /api/sessions": "sessions[], storage, limit, offset, total, has_more",
    "GET /api/sessions/{session_id}/messages": "session_id, profile, messages[], pagination {limit, order, offset, returned, has_more, total}",
    "GET /api/sessions/{session_id}/mutation-snapshot": "session_id, exists, project_id, runtime_revision, runtime_generation",
    "GET /api/plugins/kanban/boards": "boards[], current",
    "GET /api/skills": "array",
    "GET /api/cron/jobs": "array",
    "GET /api/dashboard/plugins/hub": "plugins[], orphan_dashboard_plugins[], providers",
}


def routes(repo):
    cli = repo / "hermes_cli"
    files = sorted((cli / "web_routers").glob("*.py"))
    files += [cli / "web_server.py", cli / "dashboard_auth/routes.py", repo / "plugins/kanban/dashboard/plugin_api.py"]
    paths = {}
    for file in files:
        prefix = "/api/plugins/kanban" if file.name == "plugin_api.py" else ""
        for fn in ast.walk(ast.parse(file.read_text())):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for d in fn.decorator_list:
                if not isinstance(d, ast.Call) or not isinstance(d.func, ast.Attribute) or not d.args:
                    continue
                verb = d.func.attr.upper()
                if verb not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "WEBSOCKET", "OPTIONS"):
                    continue
                path = getattr(d.args[0], "value", None)
                if isinstance(path, str) and path.startswith("/"):
                    verb = "WS" if verb == "WEBSOCKET" else verb
                    paths[f"{verb} {prefix}{path}"] = dict(source=f"{file.relative_to(repo)}#{d.lineno}",
                                                          arguments=[a.arg for a in fn.args.args])
    for name, fields in PHONE_HTTP.items():
        paths.setdefault(name, {})["jaeger_response"] = fields
        if name not in {"GET /", "GET /api/health", "GET /api/auth/providers"}:
            paths[name]["ios"] = True
    return paths


def schema(model):
    if model is None:
        return {"type": "null"}
    def clean(value):
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items() if k != "description" or not isinstance(v, str)}
        return value
    return clean(model.model_json_schema(by_alias=True))


def inventory(repo, version=None):
    sys.path.insert(0, str(repo))
    from tui_gateway.contracts import registry
    from jaeger_gateway.compat.hermes.phone_transport import PHONE_METHODS

    missing = OBSERVED - PHONE_METHODS
    if missing:
        raise ValueError(f"Unmapped iOS calls: {sorted(missing)}")
    groups = {"Web routes": routes(repo)}
    for kind in ("METHODS", "CANONICAL_METHODS", "CANONICAL_NAMESPACES", "EVENTS", "SERVER_REQUESTS"):
        group = groups[kind] = {}
        for name, contract in sorted(getattr(registry, kind).items()):
            entry = group[name] = {k: schema(getattr(contract, k)) for k in ("params", "result", "payload")
                                   if hasattr(contract, k)}
            if kind == "METHODS" and name in PHONE_METHODS:
                entry.update(ios=name in OBSERVED, jaeger="Restricted view" if name in SCOPED else "Chat adapter")
            if kind == "EVENTS" and name in STREAM:
                entry["jaeger"] = "Stream adapter"
    return dict(revision=version or subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip(),
                groups=groups, phone_allowlist=sorted(PHONE_METHODS))


def render(data):
    yield """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JaegerAI • Hermes Direct reference</title>
<style>body{font:16px/1.5 system-ui;color:#162f38;background:#f6f8f7;max-width:960px;margin:3rem auto;padding:0 1rem}
nav{position:sticky;top:0;background:#f6f8f7;padding:12px 0}input,select{padding:.65rem;border:1px solid #9cabb3;border-radius:6px;font:inherit;max-width:100%}
details{background:white;border-bottom:1px solid #dce4e5;padding:.6rem}summary{cursor:pointer;overflow-wrap:anywhere}
small{color:#10655d}pre{overflow:auto;max-height:65vh;background:#112833;color:#dff8ef;padding:1rem}h2{font-size:1.15rem}</style>
<h1>Hermes Direct · JaegerAI 0.0.9</h1>
<p>iOS indicates a request seen during the device trial. Expand a row for its fields. An empty or restricted result reflects the phone pairing. Web routes are static source declarations. RPC schemas describe Hermes server formats. Reference entries have no verified phone mapping.</p>"""
    yield f"<p>Hermes source <code>{html.escape(data['revision'][:32])}</code> · official iOS 1.0.0 (54)</p>"
    yield """<nav><input type="search" placeholder="Search names or fields" aria-label="Search">
<select aria-label="Scope"><option value="ios">Observed iOS</option><option value="mapped">Jaeger mappings</option>
<option value="">All entries</option></select> <output></output></nav>"""
    for kind, rows in data["groups"].items():
        yield f"<section><h2>{kind.replace('_', ' ').title()} ({len(rows)})</h2>"
        for name, row in sorted(rows.items()):
            mapped = row.get("jaeger") or ("HTTP adapter" if "jaeger_response" in row else "Reference")
            tag = "iOS · " if row.get("ios") else ""
            scope = ("ios " if tag else "") + ("mapped" if mapped != "Reference" else "")
            yield f'<details data-scope="{scope}"><summary>{html.escape(name)} <small>{tag}{mapped}</small></summary>'
            yield "<pre>" + html.escape(json.dumps(row, indent=2, ensure_ascii=False)) + "</pre></details>"
        yield "</section>"
    yield """<script>
const input=document.querySelector('input'),select=document.querySelector('select');
function update(){
 let n=0;
 for(const row of document.querySelectorAll('details')){
 row.hidden=!row.dataset.scope.includes(select.value)||!row.textContent.toLowerCase().includes(input.value.toLowerCase());
 if(!row.hidden)n++}
 for(const section of document.querySelectorAll('section')) section.hidden=!section.querySelector('details:not([hidden])');
 document.querySelector('output').textContent=n+' entries'}
input.oninput=select.onchange=update;update()</script></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hermes", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--version", help="Label for an installed source bundle without Git metadata")
    args = parser.parse_args()
    result = inventory(args.hermes.resolve(), args.version)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "hermes.json").write_text(json.dumps(result, indent=2))
    (args.output / "hermes.html").write_text("\n".join(render(result)))
    for group, entries in result["groups"].items():
        print(group, len(entries), "iOS", sum(bool(v.get("ios")) for v in entries.values()))
