"""Frontend-to-Backend API, JSON-RPC, and WS/SSE Event Contract Test Suite.

Prevents silent drift between Nexus frontend (frontend/nexus/src/**) and the
live Jaeger gateway (create_gateway_app(), docs/api/registry.json, and
jaeger_gateway.contracts.registry).

Run:
    ~/.jaeger/venv/bin/python -B -m pytest -p no:cacheprovider tests/test_nexus_api_contracts.py
"""

from __future__ import annotations

import ast
import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock

import jaeger_gateway.contracts  # noqa: F401 - ensure all contract registries populate
import pytest
from aiohttp.web_urldispatcher import DynamicResource, PlainResource
from jaeger_gateway.contracts.registry import CANONICAL_METHODS, GATEWAY_EVENTS
from jaeger_gateway.server import create_gateway_app

REPO_ROOT = Path(__file__).resolve().parents[1]
NEXUS_SRC = REPO_ROOT / "frontend" / "nexus" / "src"
REGISTRY_JSON = REPO_ROOT / "docs" / "api" / "registry.json"
CANONICAL_WS_HELPERS = (
    REPO_ROOT / "packages" / "jaeger-gateway" / "src" / "jaeger_gateway" / "canonical_ws_helpers.py"
)
GLOBAL_EVENTS_PY = (
    REPO_ROOT / "packages" / "jaeger-gateway" / "src" / "jaeger_gateway" / "global_events.py"
)
COORDINATION_STREAM_PY = (
    REPO_ROOT
    / "packages"
    / "jaeger-gateway"
    / "src"
    / "jaeger_gateway"
    / "runtime_modules"
    / "coordination_stream.py"
)
NEXUS_GATEWAY_INDEX = NEXUS_SRC / "gateway" / "index.ts"
NEXUS_GLOBAL_EVENTS = NEXUS_SRC / "gateway" / "global-events.ts"

# ---------------------------------------------------------------------------
# Known drift allowlists (every entry MUST still reproduce; stale entries fail)
# ---------------------------------------------------------------------------

# Gateway events registered in GATEWAY_EVENTS & emitted on /v1/rpc/ws, but not
# yet handled in frontend/nexus/src/gateway/index.ts (dropped by default branch).
KNOWN_UNHANDLED_GATEWAY_EVENTS: dict[str, str] = {
    "session.updated": (
        "Registered in contracts/events.py and emitted by canonical_ws_helpers.py, "
        "but frontend/nexus/src/gateway/index.ts translateEvent() falls through to default: return []."
    ),
    "tool.progress": (
        "Registered in contracts/events.py and emitted by canonical_ws_helpers.py (Wave 3B BUG-046), "
        "but frontend/nexus/src/gateway/index.ts translateEvent() does not yet handle tool.progress."
    ),
}

# Wire events handled in frontend/nexus/src/gateway/index.ts translateEvent() on
# /v1/rpc/ws that are NOT registered in GATEWAY_EVENTS (currently published on
# /v1/events/global SSE instead of canonical /v1/rpc/ws).
KNOWN_NON_CANONICAL_WS_EVENTS: dict[str, str] = {
    "coordination.stream": (
        "Handled in frontend/nexus/src/gateway/index.ts (and global-events.ts SSE), "
        "but published via global_events.py SSE rather than registered in GATEWAY_EVENTS."
    ),
    "session.cleared": (
        "Handled defensively in frontend/nexus/src/gateway/index.ts (Wave 2D BUG-112) alongside "
        "message.complete (cleared: true), not registered in backend GATEWAY_EVENTS."
    ),
}

# Conditionally mounted phone-bridge/auth routes recorded in docs/api/registry.json
# that are only registered when the optional Hermes phone bridge or auth manager
# is attached outside bare create_gateway_app().
CONDITIONAL_REGISTRY_OWNERS = frozenset(
    {
        "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_transport.py",
        "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/routes_hermes_iphone_bridge.py",
        "packages/jaeger-gateway/src/jaeger_gateway/auth.py",
    }
)


@dataclass(frozen=True)
class ExtractedRouteCall:
    file: str
    line: int
    method: str
    path: str
    raw: str


@dataclass(frozen=True)
class LiveRouterIndex:
    plain: dict[str, set[str]]
    dynamic: list[tuple[str, re.Pattern[str], set[str]]]

    def match(self, path: str) -> tuple[list[str], set[str]]:
        matched_paths: list[str] = []
        matched_methods: set[str] = set()
        if path in self.plain:
            matched_paths.append(path)
            matched_methods.update(self.plain[path])
        for formatter, pattern, methods in self.dynamic:
            if pattern.fullmatch(path):
                matched_paths.append(formatter)
                matched_methods.update(methods)
        return matched_paths, matched_methods


_ROUTE_START_RE = re.compile(
    r"""(?P<q>['"`])(?:\$\{[^}]+\})?(?P<path>/(?:v1|api|ws|web)(?:/[^'"`\s?#]*)?|/health(?:/[^'"`\s?#]*)?)(?P<qs>\?[^'"`]*)?(?P=q)"""
)


def _strip_ts_comments(text: str) -> str:
    clean = re.sub(r"/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), text)
    out: list[str] = []
    for line in clean.splitlines():
        s = line.lstrip()
        if s.startswith(("//", "*")):
            out.append("")
        else:
            out.append(re.sub(r"(?<!:)//.*$", "", line))
    return "\n".join(out)


def _consume_balanced(s: str, i: int, open_ch: str, close_ch: str) -> int:
    depth = 1
    i += 1
    while i < len(s) and depth > 0:
        ch = s[i]
        if ch in ('"', "'", "`"):
            q = ch
            i += 1
            while i < len(s) and s[i] != q:
                if s[i] == "\\":
                    i += 1
                i += 1
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
        i += 1
    return i


def _consume_concat_expr(text: str, pos: int, initial_path: str, has_qs: bool) -> tuple[str, int]:
    """Consume chained + expr segments following a route string literal."""
    path = initial_path
    in_qs = has_qs
    i = pos
    while True:
        m_plus = re.match(r"\s*\+\s*", text[i:])
        if not m_plus:
            break
        j = i + m_plus.end()
        if j >= len(text):
            break
        ch = text[j]
        if ch in ('"', "'", "`"):
            q = ch
            k = j + 1
            while k < len(text) and text[k] != q:
                if text[k] == "\\":
                    k += 1
                k += 1
            lit = text[j + 1 : k]
            i = k + 1
            if in_qs:
                continue
            if "?" in lit:
                path += lit.split("?", 1)[0]
                in_qs = True
            else:
                path += lit
        elif ch == "(":
            k = _consume_balanced(text, j, "(", ")")
            expr = text[j:k]
            i = k
            if in_qs:
                continue
            if "?" in expr and ("'?'" in expr or '"?"' in expr or "`?" in expr):
                in_qs = True
            else:
                path += "__param__"
        else:
            m_id = re.match(r"[A-Za-z0-9_.$]+", text[j:])
            if not m_id:
                break
            k = j + m_id.end()
            while k < len(text) and text[k] == "(":
                k = _consume_balanced(text, k, "(", ")")
                m_chain = re.match(r"\.[A-Za-z0-9_$]+", text[k:])
                if m_chain:
                    k += m_chain.end()
            expr = text[j:k]
            i = k
            if in_qs:
                continue
            if path.endswith("/"):
                path += "__param__"
            else:
                low = expr.lower()
                if any(tok in low for tok in ("qs", "query", "suffix", "params", "search")) or low == "q":
                    in_qs = True
                else:
                    path += "__param__"
    return path, i


def _is_non_call_comparison(text: str, start: int) -> bool:
    before = text[max(0, start - 60) : start]
    return bool(re.search(r"(?:===|!==|==|!=|startsWith\(|endsWith\(|includes\()\s*$", before))


def _normalize_path(raw: str) -> str:
    p = re.sub(r"\$\{[^}]+\}", "__param__", raw)
    if len(p) > 1 and p.endswith("/"):
        p = p[:-1]
    return p


def _infer_methods_at_site(text: str, start: int, end: int) -> list[str]:
    """Infer HTTP method(s) for a route expression at [start:end]."""
    before = text[max(0, start - 160) : start]
    after = text[end : min(len(text), end + 320)]

    # 0. HTML/JSX form attribute: <form method="post" action="/web/logout">
    m_form = re.search(r"""method\s*=\s*['"](GET|POST)['"]\s+action\s*=\s*$""", before, re.IGNORECASE)
    if m_form:
        return [m_form.group(1).upper()]

    # 1. Explicit method argument before path: this.call('POST', '/v1/...')
    m_before_arg = re.search(r"""['"](GET|POST|PUT|PATCH|DELETE)['"]\s*,\s*$""", before, re.IGNORECASE)
    if m_before_arg:
        return [m_before_arg.group(1).upper()]

    # 2. Method as immediate second argument: act('/v1/...', 'POST')
    m_second_arg = re.match(r"""\s*,\s*['"](GET|POST|PUT|PATCH|DELETE)['"]""", after, re.IGNORECASE)
    if m_second_arg:
        return [m_second_arg.group(1).upper()]

    # 3. Options object right after path: request('/v1/...', { method: 'POST', ... })
    m_after = re.search(r"""method\s*:\s*['"](GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)['"]""", after, re.IGNORECASE)
    if m_after:
        between = after[: m_after.start()]
        if ";" not in between and "\n  async " not in between and "\n  private " not in between:
            return [m_after.group(1).upper()]

    # 4. Method-named helper right before path: post('/v1/...')
    m_helper = re.search(
        r"""(?:\.|^|\b)(get|post|put|patch|delete|del|getJson|postJson|putJson|patchJson|deleteJson)\s*(?:<[^>]*>)?\s*\(\s*$""",
        before,
        re.IGNORECASE,
    )
    if m_helper:
        h = m_helper.group(1).lower()
        if h.startswith("post"):
            return ["POST"]
        if h.startswith("put"):
            return ["PUT"]
        if h.startswith("patch"):
            return ["PATCH"]
        if h.startswith("del"):
            return ["DELETE"]
        if h.startswith("get"):
            return ["GET"]

    return ["GET"]


def extract_route_calls_from_source(rel_path: str, text: str) -> list[ExtractedRouteCall]:
    """Extract all (method, normalized_path) backend calls from a TS/JS source file."""
    clean = _strip_ts_comments(text)
    calls: list[ExtractedRouteCall] = []

    for m in _ROUTE_START_RE.finditer(clean):
        if _is_non_call_comparison(clean, m.start()):
            continue

        full_path, expr_end = _consume_concat_expr(clean, m.end(), m.group("path"), bool(m.group("qs")))
        lineno = clean.count("\n", 0, m.start()) + 1
        base_norm = _normalize_path(full_path)

        # Check if this route literal is assigned to a local variable:
        #   const path = '/v1/...';  OR  const url = new URL('/v1/...', this.base);
        before_line = clean[max(0, clean.rfind("\n", 0, m.start()) + 1) : m.start()]
        var_match = re.search(
            r"""(?:const|let)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:new\s+URL\(\s*)?$""", before_line
        )
        if not var_match:
            before_block = clean[max(0, m.start() - 80) : m.start()]
            var_match = re.search(
                r"""(?:const|let)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:new\s+URL\(\s*)?\s*$""",
                before_block,
            )

        if var_match:
            var_name = var_match.group(1)
            scope = clean[expr_end : min(len(clean), expr_end + 650)]
            next_fn = re.search(
                r"\n\s*(?:export\s+)?(?:async\s+)?(?:function\s+|[a-zA-Z_$][a-zA-Z0-9_$]*\s*\([^)]*\)\s*\{)",
                scope,
            )
            if next_fn:
                scope = scope[: next_fn.start()]

            resolved_any = False

            # Pattern A: fetch(var + '/suffix', { method: 'POST' }) or this.call('POST', var.pathname + '/ticket')
            suffix_re = re.compile(
                rf"""\b{re.escape(var_name)}(?:\.pathname)?\s*\+\s*(['"])(/[^'"]+)\1"""
            )
            for sm in suffix_re.finditer(scope):
                sub_path = _normalize_path(base_norm + sm.group(2))
                sub_methods = _infer_methods_at_site(scope, sm.start(), sm.end())
                sub_line = lineno + clean[expr_end : expr_end + sm.start()].count("\n")
                for meth in sub_methods:
                    calls.append(ExtractedRouteCall(rel_path, sub_line, meth, sub_path, full_path + sm.group(2)))
                resolved_any = True

            # Pattern B: new WebSocket(var)
            if re.search(rf"""new\s+WebSocket\(\s*{re.escape(var_name)}\b(?!\s*\.\s*pathname\b)(?!\s*\+)""", scope):
                calls.append(ExtractedRouteCall(rel_path, lineno, "GET", base_norm, full_path))
                resolved_any = True

            # Pattern C: this.call(cond ? 'POST' : 'GET', var, ...) or this.call('DELETE', var)
            call_ternary = re.search(
                rf"""\.call(?:<[^>]*>)?\(\s*[^,]*['"](GET|POST|PUT|PATCH|DELETE)['"]\s*:\s*['"](GET|POST|PUT|PATCH|DELETE)['"]\s*,\s*{re.escape(var_name)}\b(?!\s*\.\s*pathname\b)(?!\s*\+)""",
                scope,
                re.IGNORECASE,
            )
            if call_ternary:
                for meth in (call_ternary.group(1).upper(), call_ternary.group(2).upper()):
                    calls.append(ExtractedRouteCall(rel_path, lineno, meth, base_norm, full_path))
                resolved_any = True
            else:
                call_single = re.search(
                    rf"""\.call(?:<[^>]*>)?\(\s*['"](GET|POST|PUT|PATCH|DELETE)['"]\s*,\s*{re.escape(var_name)}\b(?!\s*\.\s*pathname\b)(?!\s*\+)""",
                    scope,
                    re.IGNORECASE,
                )
                if call_single:
                    calls.append(
                        ExtractedRouteCall(rel_path, lineno, call_single.group(1).upper(), base_norm, full_path)
                    )
                    resolved_any = True

            if resolved_any:
                continue

        methods = _infer_methods_at_site(clean, m.start(), expr_end)
        for meth in methods:
            calls.append(ExtractedRouteCall(rel_path, lineno, meth, base_norm, full_path))

    return calls


def collect_nexus_route_calls(src_root: Path = NEXUS_SRC) -> list[ExtractedRouteCall]:
    calls: list[ExtractedRouteCall] = []
    for path in sorted(src_root.rglob("*")):
        if not path.is_file() or path.suffix not in (".ts", ".tsx", ".js", ".jsx"):
            continue
        rel = path.relative_to(src_root).as_posix()
        if ".test." in rel or "__tests__" in rel or rel.endswith(("testkit.ts", ".generated.ts")):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        calls.extend(extract_route_calls_from_source(f"frontend/nexus/src/{rel}", text))
    return calls


def build_live_router_index() -> LiveRouterIndex:
    with tempfile.TemporaryDirectory(prefix="jaeger-contract-test-") as tmp_dir:
        store = MagicMock()
        store.db_path = Path(tmp_dir) / "jaeger.db"
        app = create_gateway_app(store=store, coordinator=MagicMock(), hub=MagicMock())
    plain: dict[str, set[str]] = {}
    dynamic: list[tuple[str, re.Pattern[str], set[str]]] = []
    for res in app.router.resources():
        info = res.get_info()
        methods = {route.method for route in res}
        if isinstance(res, PlainResource):
            plain.setdefault(info["path"], set()).update(methods)
        elif isinstance(res, DynamicResource):
            pat = info["pattern"]
            if not any(pat.fullmatch(f"/{pfx}/__nonexistent_contract_probe__/xyz") for pfx in ("v1", "api", "ws", "web", "webapp")):
                dynamic.append((info["formatter"], pat, methods))
    # Include middleware-served /web/* endpoints verified against unified_access.py
    ua_path = REPO_ROOT / "packages" / "jaeger-gateway" / "src" / "jaeger_gateway" / "unified_access.py"
    ua_text = ua_path.read_text(encoding="utf-8")
    if "'/web/members'" in ua_text or '"/web/members"' in ua_text:
        plain.setdefault("/web/members", set()).update({"GET", "POST"})
    if "'/web/me'" in ua_text or '"/web/me"' in ua_text:
        plain.setdefault("/web/me", set()).add("GET")
    return LiveRouterIndex(plain=plain, dynamic=dynamic)


@pytest.fixture(scope="module")
def live_router() -> LiveRouterIndex:
    return build_live_router_index()


def _extract_nexus_ws_handled_events() -> dict[str, list[str]]:
    """Extract canonical wire event names handled in frontend/nexus/src/gateway/index.ts."""
    text = NEXUS_GATEWAY_INDEX.read_text(encoding="utf-8")
    handled: dict[str, list[str]] = {}
    case_re = re.compile(r"""case\s+['"]([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)['"]\s*:""")
    eq_re = re.compile(r"""event\.event\s*===\s*['"]([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)['"]""")
    for lineno, line in enumerate(text.splitlines(), 1):
        for m in case_re.finditer(line):
            handled.setdefault(m.group(1), []).append(f"frontend/nexus/src/gateway/index.ts:{lineno}")
        for m in eq_re.finditer(line):
            handled.setdefault(m.group(1), []).append(f"frontend/nexus/src/gateway/index.ts:{lineno}")
    return handled


def _extract_translate_hub_event_names() -> set[str]:
    """Use Python AST to extract every canonical event name returned by translate_hub_event()."""
    tree = ast.parse(CANONICAL_WS_HELPERS.read_text(encoding="utf-8"))
    returned: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and (node.name == "translate_hub_event" or node.name.startswith("_translate_")):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Return) and isinstance(sub.value, ast.Tuple) and sub.value.elts:
                    first = sub.value.elts[0]
                    if isinstance(first, ast.Constant) and isinstance(first.value, str):
                        returned.add(first.value)
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.If)
                    and isinstance(sub.test, ast.Compare)
                    and isinstance(sub.test.left, ast.Name)
                    and sub.test.left.id == "raw_event"
                    and len(sub.test.comparators) == 1
                    and isinstance(sub.test.comparators[0], ast.Constant)
                    and isinstance(sub.test.comparators[0].value, str)
                ):
                        for stmt in ast.walk(sub):
                            if (
                                isinstance(stmt, ast.Return)
                                and isinstance(stmt.value, ast.Tuple)
                                and stmt.value.elts
                                and isinstance(stmt.value.elts[0], ast.Name)
                                and stmt.value.elts[0].id == "raw_event"
                            ):
                                returned.add(sub.test.comparators[0].value)
    return returned


# ---------------------------------------------------------------------------
# Contract tests
# ---------------------------------------------------------------------------


def test_nexus_http_and_ws_routes_exist_in_live_gateway(live_router: LiveRouterIndex) -> None:
    calls = collect_nexus_route_calls()
    assert len(calls) >= 350, f"Expected >= 350 Nexus route calls, only extracted {len(calls)}"

    missing: list[str] = []
    wrong_method: list[str] = []

    for call in calls:
        matched_paths, matched_methods = live_router.match(call.path)
        if not matched_paths:
            missing.append(f"  {call.file}:{call.line}  {call.method:6s} {call.path}  (raw: {call.raw})")
        elif call.method not in matched_methods and "*" not in matched_methods:
            allowed = ",".join(sorted(matched_methods))
            wrong_method.append(
                f"  {call.file}:{call.line}  {call.method:6s} {call.path}  (allowed: [{allowed}], matched: {matched_paths})"
            )

    errors: list[str] = []
    if missing:
        errors.append(f"Nexus calls targeting nonexistent gateway routes ({len(missing)}):\n" + "\n".join(missing))
    if wrong_method:
        errors.append(f"Nexus calls using unsupported HTTP method ({len(wrong_method)}):\n" + "\n".join(wrong_method))
    assert not errors, "\n\n".join(errors)


def test_api_registry_gateway_routes_exist_in_live_gateway(live_router: LiveRouterIndex) -> None:
    reg = json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))
    web_entries = [
        e
        for e in reg.get("entries", [])
        if e.get("surface") == "Web routes" and e.get("repo_status") == "registered"
    ]
    assert len(web_entries) >= 350, f"Unexpectedly few registered Web routes in registry.json: {len(web_entries)}"

    missing: list[str] = []
    for entry in web_entries:
        owner = (entry.get("ownership") or {}).get("file") or ""
        if owner in CONDITIONAL_REGISTRY_OWNERS:
            continue
        name = str(entry.get("name") or "")
        parts = name.split(" ", 1)
        if len(parts) != 2:
            continue
        method = "GET" if parts[0].upper() == "WS" else parts[0].upper()
        sample_path = re.sub(r"\{[^}]+\}", "__param__", parts[1].strip())
        matched_paths, matched_methods = live_router.match(sample_path)
        if not matched_paths or (method not in matched_methods and "*" not in matched_methods):
            missing.append(f"  {name}  (owner: {owner})")

    assert not missing, (
        f"docs/api/registry.json lists {len(missing)} registered Web route(s) absent from live create_gateway_app():\n"
        + "\n".join(missing)
    )


def test_nexus_jsonrpc_methods_exist_in_canonical_registry() -> None:
    rpc_re = re.compile(r"""\.(?:call|request)\(\s*['"]([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)['"]""")
    found: dict[str, list[str]] = {}
    for path in sorted(NEXUS_SRC.rglob("*")):
        if not path.is_file() or path.suffix not in (".ts", ".tsx"):
            continue
        rel = path.relative_to(NEXUS_SRC).as_posix()
        if ".test." in rel or "__tests__" in rel or rel.endswith(("testkit.ts", ".generated.ts")):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            for m in rpc_re.finditer(line):
                found.setdefault(m.group(1), []).append(f"frontend/nexus/src/{rel}:{lineno}")

    assert len(found) >= 5, f"Expected >= 5 Nexus JSON-RPC methods, found {sorted(found)}"
    unknown = [
        f"  {method}  ({', '.join(sites)})"
        for method, sites in sorted(found.items())
        if method not in CANONICAL_METHODS
    ]
    assert not unknown, "Nexus calls unregistered JSON-RPC method(s):\n" + "\n".join(unknown)


def test_canonical_ws_helpers_only_emit_registered_events() -> None:
    emitted = _extract_translate_hub_event_names()
    assert len(emitted) >= 12, f"Expected >= 12 translated canonical events, extracted {sorted(emitted)}"
    unregistered = sorted(emitted - set(GATEWAY_EVENTS))
    assert not unregistered, (
        f"canonical_ws_helpers.translate_hub_event() returns unregistered event(s): {unregistered}"
    )


def test_nexus_canonical_ws_event_parity() -> None:
    handled = _extract_nexus_ws_handled_events()
    canonical = set(GATEWAY_EVENTS)
    handled_names = set(handled)

    # 1. Every event Nexus handles on /v1/rpc/ws must be in GATEWAY_EVENTS (or explicitly allowlisted drift).
    unexpected_fe = sorted(handled_names - canonical - set(KNOWN_NON_CANONICAL_WS_EVENTS))
    assert not unexpected_fe, (
        "Nexus frontend/nexus/src/gateway/index.ts handles unknown/misspelled WS event(s):\n"
        + "\n".join(f"  {ev}  ({', '.join(handled[ev])})" for ev in unexpected_fe)
    )

    # 2. Every event in GATEWAY_EVENTS must be handled by Nexus (or explicitly allowlisted).
    unexpected_unhandled = sorted(canonical - handled_names - set(KNOWN_UNHANDLED_GATEWAY_EVENTS))
    assert not unexpected_unhandled, (
        "Backend GATEWAY_EVENTS not handled by frontend/nexus/src/gateway/index.ts:\n"
        + "\n".join(f"  {ev}" for ev in unexpected_unhandled)
    )

    # 3. Guard against stale allowlist entries: fail immediately once a known drift item is fixed.
    stale_unhandled = sorted(set(KNOWN_UNHANDLED_GATEWAY_EVENTS) & handled_names)
    assert not stale_unhandled, (
        f"Remove fixed event(s) from KNOWN_UNHANDLED_GATEWAY_EVENTS: {stale_unhandled}"
    )
    stale_non_canonical = sorted(set(KNOWN_NON_CANONICAL_WS_EVENTS) & canonical)
    assert not stale_non_canonical, (
        f"Remove now-registered event(s) from KNOWN_NON_CANONICAL_WS_EVENTS: {stale_non_canonical}"
    )
    stale_removed = sorted(set(KNOWN_NON_CANONICAL_WS_EVENTS) - handled_names)
    assert not stale_removed, (
        f"Remove no-longer-handled event(s) from KNOWN_NON_CANONICAL_WS_EVENTS: {stale_removed}"
    )


def test_nexus_sse_global_events_match_backend_publishers() -> None:
    fe_text = NEXUS_GLOBAL_EVENTS.read_text(encoding="utf-8")
    sse_listeners = {
        m.group(1)
        for m in re.finditer(r"""addEventListener\(\s*['"]([a-zA-Z0-9_.-]+)['"]""", fe_text)
        if m.group(1) != "message"
    }
    assert sse_listeners, "Expected at least one named SSE addEventListener in global-events.ts"

    backend_text = (
        GLOBAL_EVENTS_PY.read_text(encoding="utf-8")
        + "\n"
        + COORDINATION_STREAM_PY.read_text(encoding="utf-8")
    )
    backend_events = set(re.findall(r"""['"]([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)['"]""", backend_text))

    missing = sorted(sse_listeners - backend_events)
    assert not missing, (
        f"Nexus global-events.ts listens for SSE event(s) not published by backend: {missing}"
    )


def test_contract_extractor_catches_drift_and_parses_edge_cases(live_router: LiveRouterIndex) -> None:
    sample_ts = """
    async function demo(id: string, qs: string) {
      await this.call('GET', '/v1/sessions');
      await this.call('POST', '/v1/projects/' + encodeURIComponent(id) + '/steps/' + encodeURIComponent(id) + '/verify');
      await fetch(`/v1/does/not/exist/${id}?limit=10`, { method: 'POST' });
      await this.call('DELETE', '/health');
      if (path === '/v1/nonexistent/comparison/only') return;
    }
    """
    calls = extract_route_calls_from_source("synthetic.ts", sample_ts)
    got = [(c.method, c.path) for c in calls]
    assert ("GET", "/v1/sessions") in got
    assert ("POST", "/v1/projects/__param__/steps/__param__/verify") in got
    assert ("POST", "/v1/does/not/exist/__param__") in got
    assert ("DELETE", "/health") in got
    assert not any("/v1/nonexistent/comparison/only" in c.path for c in calls)

    # Verify live router catches both the missing route and the wrong method on /health
    assert live_router.match("/v1/does/not/exist/__param__")[0] == []
    health_paths, health_methods = live_router.match("/health")
    assert health_paths == ["/health"]
    assert "DELETE" not in health_methods
