#!/usr/bin/env python3
"""Layer 1: Hermes-Calibrated Differential Oracle for JaegerAI.

Calibrates directly against the installed Hermes Agent (strictly read-only, zero
secrets copied, zero Hermes modifications) and compares live JaegerAI against it:
  1. Live Public Discovery Diff: Hermes (:9120) vs Jaeger (:33418) on /api/status,
     /api/auth/providers, and unauthenticated 401 fail-closed contracts.
  2. Installed Hermes Contract Calibration: reads Hermes's typed Pydantic
     `tui_gateway.contracts` catalog (CANONICAL_METHODS, EVENTS, SERVER_REQUESTS)
     in a read-only subprocess so any Hermes update immediately surfaces new RPC
     methods or parameters that Jaeger hasn't bridged yet.
  3. Live Jaeger iOS HTTP & WS Response Schema Validation: validates real live
     responses from Jaeger (:33418) against the Hermes iOS Codable field schemas
     (e.g. billing_base_url, actual_cost_usd, session_id, resolved_id, last_active).

Any drift outside `scripts/differential_intentional_diffs.json` is reported as a
structured finding and fails with exit code 1 when `--fail-on-drift` is set.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HERMES_URL = "http://127.0.0.1:9120"
DEFAULT_JAEGER_URL = "http://127.0.0.1:33418"
DEFAULT_HERMES_APP = Path(
    "/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent"
)
DEFAULT_ALLOWLIST = Path(__file__).resolve().with_name("differential_intentional_diffs.json")

#: Core iOS / daily-driver canonical WS methods whose params must stay aligned with Hermes.
CORE_CANONICAL_METHODS: tuple[str, ...] = (
    "client.hello",
    "runtime.describe",
    "prompt.submit",
    "prompt.stop",
    "prompt.steer",
    "session.list",
    "session.create",
    "session.resume",
    "session.update",
    "session.delete",
    "session.interrupt",
    "request.respond",
    "groups.capabilities",
)

#: Required Hermes iOS Codable fields on live `/api/sessions` rows.
REQUIRED_IOS_SESSION_KEYS: dict[str, tuple[type, ...]] = {
    "id": (str,),
    "session_id": (str,),
    "resolved_id": (str,),
    "title": (str,),
    "started_at": (int, float),
    "last_active": (int, float),
    "message_count": (int,),
    "archived": (bool,),
    "pinned": (bool,),
    "profile": (str,),
    "source": (str,),
    "input_tokens": (int,),
    "output_tokens": (int,),
    "estimated_cost_usd": (int, float),
    "actual_cost_usd": (int, float),
    "billing_base_url": (str, type(None)),
}

#: Required fields on live `/api/profiles` rows.
REQUIRED_IOS_PROFILE_KEYS: dict[str, tuple[type, ...]] = {
    "name": (str,),
    "display_name": (str,),
    "is_default": (bool,),
}

#: Required fields on `/api/status` that Hermes iOS relies on at discovery time.
REQUIRED_STATUS_KEYS: dict[str, tuple[type, ...]] = {
    "ok": (bool,),
    "gateway_running": (bool,),
    "gateway_state": (str,),
    "auth_required": (bool,),
    "auth_providers": (list,),
    "auth_flows": (list,),
    "version": (str,),
}


def load_allowlist(path: Path | None = None) -> dict[str, Any]:
    target = path or DEFAULT_ALLOWLIST
    if not target.is_file():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))


def _http_get(url: str, headers: dict[str, str] | None = None, timeout: float = 5.0) -> tuple[int, Any]:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw)
            except ValueError:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def _http_post(url: str, body: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 5.0) -> tuple[int, Any]:
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def validate_object_schema(
    obj: dict[str, Any],
    required_schema: dict[str, tuple[type, ...]],
    *,
    label: str,
) -> list[dict[str, Any]]:
    """Validate required keys & Python value types on a JSON object, catching missing Codable fields."""
    drifts: list[dict[str, Any]] = []
    for key, expected_types in required_schema.items():
        if key not in obj:
            drifts.append({
                "kind": "missing_key",
                "surface": label,
                "key": key,
                "detail": f"{label} missing required Hermes key {key!r}",
            })
            continue
        val = obj[key]
        # bool is a subclass of int in Python; enforce strict bool vs int separation.
        if isinstance(val, bool) and bool not in expected_types:
            drifts.append({
                "kind": "type_mismatch",
                "surface": label,
                "key": key,
                "detail": f"{label}.{key} is bool, expected {[t.__name__ for t in expected_types]}",
            })
        elif not isinstance(val, expected_types):
            drifts.append({
                "kind": "type_mismatch",
                "surface": label,
                "key": key,
                "detail": f"{label}.{key} has type {type(val).__name__}, expected {[t.__name__ for t in expected_types]}",
            })
    return drifts


def diff_public_status(
    hermes_status: dict[str, Any],
    jaeger_status: dict[str, Any],
    *,
    ignored_keys: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Compare live Hermes `/api/status` keys/types against live Jaeger `/api/status`."""
    drifts: list[dict[str, Any]] = []
    ignore = ignored_keys or set()
    drifts.extend(validate_object_schema(jaeger_status, REQUIRED_STATUS_KEYS, label="jaeger:/api/status"))
    for key, hval in hermes_status.items():
        if key in ignore:
            continue
        if key not in jaeger_status:
            drifts.append({
                "kind": "missing_hermes_status_key",
                "surface": "/api/status",
                "key": key,
                "detail": f"Hermes /api/status exposes {key!r} ({type(hval).__name__}) but Jaeger omits it",
            })
            continue
        jval = jaeger_status[key]
        if hval is not None and jval is not None and type(hval) is not type(jval):
            drifts.append({
                "kind": "status_type_mismatch",
                "surface": "/api/status",
                "key": key,
                "detail": f"/api/status.{key} is {type(jval).__name__} on Jaeger vs {type(hval).__name__} on Hermes",
            })
    return drifts


def calibrate_hermes_contracts(hermes_app_dir: Path = DEFAULT_HERMES_APP) -> dict[str, Any] | None:
    """Extract Hermes's live typed contract catalog in a read-only isolated subprocess."""
    if not (hermes_app_dir / "tui_gateway" / "contracts").is_dir():
        return None
    snippet = "\n".join([
        "import json, sys",
        f"sys.path.insert(0, {str(hermes_app_dir)!r})",
        "import tui_gateway.contracts",
        "from tui_gateway.contracts.registry import CANONICAL_METHODS, METHODS, EVENTS, SERVER_REQUESTS",
        "out = {",
        "    'canonical_methods': {},",
        "    'methods': sorted(METHODS.keys()),",
        "    'events': sorted(EVENTS.keys()),",
        "    'server_requests': sorted(SERVER_REQUESTS.keys()),",
        "}",
        "for name, spec in CANONICAL_METHODS.items():",
        "    pf = sorted(spec.params.model_fields.keys()) if hasattr(spec.params, 'model_fields') else []",
        "    rf = sorted(spec.result.model_fields.keys()) if hasattr(spec.result, 'model_fields') else []",
        "    out['canonical_methods'][name] = {'params': pf, 'result': rf}",
        "print(json.dumps(out))",
    ])
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run(
        [sys.executable, "-B", "-c", snippet],
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return json.loads(proc.stdout)


def extract_jaeger_contracts() -> dict[str, Any]:
    """Extract Jaeger's canonical WS contracts + phone compat surface."""
    from jaeger_gateway.compat.hermes.phone_protocol import (
        PHONE_PROMPT_ACCEPTED_PARAMS,
        POLICY_BLOCKED_SERVER_REQUESTS,
        SUPPORTED_SERVER_REQUESTS,
    )
    from jaeger_gateway.compat.hermes.phone_transport import PHONE_METHODS
    from jaeger_gateway.contracts import CANONICAL_METHODS, GATEWAY_EVENTS, SERVER_REQUESTS

    canonical: dict[str, dict[str, list[str]]] = {}
    for name, spec in CANONICAL_METHODS.items():
        pf = sorted(spec.params.model_fields.keys()) if hasattr(spec.params, "model_fields") else []
        rf = sorted(spec.result.model_fields.keys()) if hasattr(spec.result, "model_fields") else []
        canonical[name] = {"params": pf, "result": rf}
    # Include prompt.submit phone adapter extensions handled by `phone_params`.
    if "prompt.submit" in canonical:
        canonical["prompt.submit"]["params"] = sorted(
            set(canonical["prompt.submit"]["params"]) | set(PHONE_PROMPT_ACCEPTED_PARAMS)
        )
    return {
        "canonical_methods": canonical,
        "phone_rpc_methods": sorted(PHONE_METHODS),
        "events": sorted(GATEWAY_EVENTS.keys()),
        "server_requests": sorted(set(SERVER_REQUESTS.keys()) | set(SUPPORTED_SERVER_REQUESTS)),
        "blocked_server_requests": sorted(POLICY_BLOCKED_SERVER_REQUESTS),
    }


def diff_contracts(
    hermes_cal: dict[str, Any],
    jaeger_cal: dict[str, Any],
    *,
    allowlist: dict[str, Any],
) -> list[dict[str, Any]]:
    """Compare calibrated Hermes contracts against Jaeger's implemented contracts."""
    drifts: list[dict[str, Any]] = []
    ignored_prefixes = tuple(allowlist.get("ignored_hermes_method_prefixes") or ())
    ignored_sr = set(allowlist.get("ignored_hermes_server_requests") or ())
    ignored_prompt_params = set(allowlist.get("ignored_prompt_submit_params") or ())

    j_all_methods = set(jaeger_cal["canonical_methods"].keys()) | set(jaeger_cal.get("phone_rpc_methods") or ())
    for method_name in CORE_CANONICAL_METHODS:
        if method_name not in hermes_cal["canonical_methods"]:
            continue
        if any(method_name.startswith(p) for p in ignored_prefixes):
            continue
        if method_name not in j_all_methods:
            drifts.append({
                "kind": "missing_canonical_method",
                "surface": "ws_contract",
                "key": method_name,
                "detail": f"Core Hermes canonical method {method_name!r} is missing in Jaeger",
            })

    # Check prompt.submit params specifically (high-churn surface for iOS retry/voice/attachments).
    h_prompt_params = set((hermes_cal["canonical_methods"].get("prompt.submit") or {}).get("params") or ())
    j_prompt_params = set((jaeger_cal["canonical_methods"].get("prompt.submit") or {}).get("params") or ())
    for param in sorted(h_prompt_params - j_prompt_params - ignored_prompt_params):
        drifts.append({
            "kind": "missing_prompt_submit_param",
            "surface": "ws:prompt.submit",
            "key": param,
            "detail": f"Hermes prompt.submit accepts {param!r} which Jaeger neither implements nor allowlists",
        })

    # Check server requests (excluding policy-blocked sudo/vault requests).
    h_sr = set(hermes_cal.get("server_requests") or ())
    j_sr = set(jaeger_cal.get("server_requests") or ()) | set(jaeger_cal.get("blocked_server_requests") or ())
    for sr in sorted(h_sr - j_sr - ignored_sr):
        drifts.append({
            "kind": "missing_server_request",
            "surface": "ws_server_requests",
            "key": sr,
            "detail": f"Hermes server_request {sr!r} is not handled or policy-classified in Jaeger",
        })

    return drifts


def _load_jaeger_phone_token(state_dir: Path) -> str | None:
    tok_path = state_dir / "phone_bridge_tokens.json"
    if not tok_path.is_file():
        return None
    data = json.loads(tok_path.read_text(encoding="utf-8"))
    now = time.time()
    for tok, info in data.items():
        if isinstance(info, dict) and "refresh_for" not in info and float(info.get("expires_at") or 0) > now:
            return str(tok)
    return None


async def _probe_jaeger_ws(jaeger_url: str, phone_token: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import aiohttp

    drifts: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    st, ticket_body = _http_post(f"{jaeger_url}/api/auth/ws-ticket", {}, headers={"Authorization": f"Bearer {phone_token}"})
    ticket = ticket_body.get("ticket") if isinstance(ticket_body, dict) else None
    if st != 200 or not ticket:
        drifts.append({
            "kind": "ws_ticket_failed",
            "surface": "jaeger:/api/auth/ws-ticket",
            "key": "ticket",
            "detail": f"POST /api/auth/ws-ticket returned HTTP {st}",
        })
        return drifts, meta

    ws_url = jaeger_url.replace("http://", "ws://").replace("https://", "wss://") + f"/api/ws?ticket={ticket}"
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(ws_url, headers={"Authorization": f"Bearer {phone_token}"}, timeout=10) as ws:
            async def rpc(req_id: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
                await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    msg = await ws.receive_json(timeout=max(0.5, deadline - time.monotonic()))
                    if isinstance(msg, dict) and msg.get("id") == req_id:
                        return msg
                return {"error": {"message": "timeout"}}

            for idx, (m_name, m_params) in enumerate(
                (
                    ("client.hello", {"capabilities": ["hermes-gateway-v1"]}),
                    ("runtime.describe", {}),
                    ("session.list", {"limit": 50, "archived": "exclude"}),
                    ("model.options", {}),
                    ("groups.capabilities", {}),
                    ("usage.bars", {}),
                    ("subscription.state", {}),
                ),
                1,
            ):
                resp = await rpc(f"oracle_{idx}", m_name, m_params)
                if "error" in resp:
                    drifts.append({
                        "kind": "ws_rpc_error",
                        "surface": f"jaeger:ws:{m_name}",
                        "key": m_name,
                        "detail": f"WS {m_name} failed: {resp['error']}",
                    })
                else:
                    meta[m_name] = sorted((resp.get("result") or {}).keys()) if isinstance(resp.get("result"), dict) else type(resp.get("result")).__name__
    return drifts, meta


def run_oracle(
    *,
    hermes_url: str = DEFAULT_HERMES_URL,
    jaeger_url: str = DEFAULT_JAEGER_URL,
    hermes_app_dir: Path = DEFAULT_HERMES_APP,
    state_dir: Path | None = None,
    allowlist_path: Path | None = None,
) -> dict[str, Any]:
    sdir = state_dir or (Path.home() / ".jaeger")
    allowlist = load_allowlist(allowlist_path)
    drifts: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}

    # 1. Live Hermes vs Live Jaeger public discovery diff
    h_st, h_status = _http_get(f"{hermes_url}/api/status")
    j_st, j_status = _http_get(f"{jaeger_url}/api/status")
    checks["live_hermes_reachable"] = h_st == 200 and isinstance(h_status, dict)
    checks["live_jaeger_reachable"] = j_st == 200 and isinstance(j_status, dict)
    if checks["live_hermes_reachable"] and checks["live_jaeger_reachable"]:
        checks["hermes_version"] = h_status.get("version")
        checks["jaeger_version"] = j_status.get("version")
        drifts.extend(
            diff_public_status(
                h_status,
                j_status,
                ignored_keys=set(allowlist.get("ignored_api_status_keys") or ()),
            )
        )
    elif not checks["live_jaeger_reachable"]:
        drifts.append({"kind": "jaeger_unreachable", "surface": "/api/status", "key": "http", "detail": f"Jaeger /api/status HTTP {j_st}"})

    # Unauthenticated fail-closed differential check on /api/sessions
    j_unauth_st, _ = _http_get(f"{jaeger_url}/api/sessions")
    checks["jaeger_unauth_sessions_status"] = j_unauth_st
    if j_unauth_st != 401:
        drifts.append({
            "kind": "auth_fail_open",
            "surface": "jaeger:/api/sessions",
            "key": "status",
            "detail": f"Unauthenticated /api/sessions returned HTTP {j_unauth_st}, expected 401",
        })

    # 2. Installed Hermes contract calibration vs Jaeger contracts
    hermes_cal = calibrate_hermes_contracts(hermes_app_dir)
    checks["hermes_contracts_calibrated"] = hermes_cal is not None
    if hermes_cal is not None:
        checks["hermes_canonical_count"] = len(hermes_cal["canonical_methods"])
        checks["hermes_events_count"] = len(hermes_cal["events"])
        jaeger_cal = extract_jaeger_contracts()
        drifts.extend(diff_contracts(hermes_cal, jaeger_cal, allowlist=allowlist))

    # 3. Live Jaeger authenticated iOS HTTP + WS Codable schema validation
    phone_token = _load_jaeger_phone_token(sdir)
    checks["jaeger_phone_token_present"] = bool(phone_token)
    if phone_token:
        hdr = {"Authorization": f"Bearer {phone_token}"}
        st_prof, prof_body = _http_get(f"{jaeger_url}/api/profiles", headers=hdr)
        if st_prof != 200 or not isinstance(prof_body, dict) or not prof_body.get("profiles"):
            drifts.append({"kind": "http_error", "surface": "jaeger:/api/profiles", "key": "profiles", "detail": f"HTTP {st_prof}"})
        else:
            checks["jaeger_profiles_count"] = len(prof_body["profiles"])
            drifts.extend(validate_object_schema(prof_body["profiles"][0], REQUIRED_IOS_PROFILE_KEYS, label="jaeger:/api/profiles[0]"))

        st_sess, sess_body = _http_get(f"{jaeger_url}/api/sessions?archived=exclude&limit=50&order=recent", headers=hdr)
        if st_sess != 200 or not isinstance(sess_body, dict):
            drifts.append({"kind": "http_error", "surface": "jaeger:/api/sessions", "key": "sessions", "detail": f"HTTP {st_sess}"})
        else:
            rows = sess_body.get("sessions") or []
            checks["jaeger_ios_active_sessions"] = len(rows)
            for idx, row in enumerate(rows[:5]):
                drifts.extend(validate_object_schema(row, REQUIRED_IOS_SESSION_KEYS, label=f"jaeger:/api/sessions[{idx}]"))

        for endpoint in ("/api/cron/jobs", "/api/skills", "/api/dashboard/plugins/hub"):
            st_ep, _ = _http_get(f"{jaeger_url}{endpoint}", headers=hdr)
            if st_ep != 200:
                drifts.append({"kind": "http_error", "surface": f"jaeger:{endpoint}", "key": "status", "detail": f"HTTP {st_ep}"})

        ws_drifts, ws_meta = asyncio.run(_probe_jaeger_ws(jaeger_url, phone_token))
        drifts.extend(ws_drifts)
        checks["jaeger_ws_rpc"] = ws_meta

    return {
        "ok": len(drifts) == 0,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checks": checks,
        "drift_count": len(drifts),
        "drifts": drifts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-url", default=DEFAULT_HERMES_URL)
    parser.add_argument("--jaeger-url", default=DEFAULT_JAEGER_URL)
    parser.add_argument("--out", default="/tmp/jaeger-differential-oracle")
    parser.add_argument("--fail-on-drift", action="store_true")
    args = parser.parse_args()

    report = run_oracle(hermes_url=args.hermes_url, jaeger_url=args.jaeger_url)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / "report.json"
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(
        f"[differential-oracle] ok={report['ok']} drifts={report['drift_count']} "
        f"hermes_ver={report['checks'].get('hermes_version')} jaeger_ver={report['checks'].get('jaeger_version')} "
        f"report={out_json}"
    )
    for d in report["drifts"]:
        print(f"  DRIFT [{d['kind']}] {d['surface']}: {d['detail']}")
    return 0 if (report["ok"] or not args.fail_on_drift) else 1


if __name__ == "__main__":
    raise SystemExit(main())
