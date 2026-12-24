#!/usr/bin/env python3
"""
Deterministic static & contract auditor for Hermes Agent <-> Jaeger AI groupchat,
RoomLink v2, bot_relay DMs, H23 LAN peer links, and external-ingress safety gates.
"""
import argparse
import json
import re
import sys
from pathlib import Path


def resolve_repo_dir(raw: str | None) -> Path:
    if raw:
        return Path(raw).expanduser().resolve()
    if (Path.cwd() / "packages" / "jaeger-gateway").is_dir():
        return Path.cwd()
    fb = Path.home() / "GitHub" / "JaegerAI"
    return fb if (fb / "packages" / "jaeger-gateway").is_dir() else Path.cwd()


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def add_finding(findings: list, fid: str, severity: str, file_rel: str, title: str, detail: str):
    findings.append({
        "id": fid,
        "severity": severity,
        "file": file_rel,
        "title": title,
        "detail": detail,
    })


def run_audit(repo: Path) -> dict:
    gw = repo / "packages" / "jaeger-gateway" / "src" / "jaeger_gateway"
    findings: list[dict] = []

    relay_path = gw / "compat" / "hermes" / "phone_ws_rpc_groups_relay.py"
    relay_txt = read_text(relay_path)

    ws_path = gw / "routes_canonical_ws.py"
    ws_txt = read_text(ws_path)

    ops_path = gw / "compat" / "hermes" / "phone_ws_rpc_groups_ops.py"
    ops_txt = read_text(ops_path)

    rl_api_path = gw / "compat" / "hermes" / "phone_api_roomlink.py"
    rl_api_txt = read_text(rl_api_path)

    rl_rt_path = gw / "compat" / "hermes" / "phone_roomlink_runtime.py"
    rl_rt_txt = read_text(rl_rt_path)

    peers_path = gw / "peer_links.py"
    peers_txt = read_text(peers_path)

    routes_peers_path = gw / "routes_peers.py"
    routes_peers_txt = read_text(routes_peers_path)

    # 1. P0: bot_relay.deliver invalid prompt.submit schema ("text" instead of "prompt" + missing input_id)
    if re.search(r'dispatch\s*\(\s*["\']prompt\.submit["\']\s*,\s*\{[^}]*["\']text["\']', relay_txt, re.S):
        add_finding(
            findings, "P0-BOT-RELAY-SCHEMA", "P0",
            "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_ws_rpc_groups_relay.py",
            "bot_relay.deliver passes invalid 'text' key to prompt.submit",
            "PromptSubmitParams forbids extra keys and requires 'input_id' and 'prompt'; ContractValidationError is silently swallowed.",
        )

    # 2. P0: bot_relay.deliver returns non-terminal status="admitted" without reply
    if re.search(r'["\']status["\']\s*:\s*["\']admitted["\']', relay_txt) and '"settled"' not in relay_txt and "'settled'" not in relay_txt:
        add_finding(
            findings, "P0-BOT-RELAY-DEADLOCK", "P0",
            "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_ws_rpc_groups_relay.py",
            "bot_relay.deliver returns 'admitted' instead of terminal 'settled'/'failed' with reply",
            "Hermes Desktop relay only forwards bot_relay.reply on status === 'settled'/'failed', causing a 25-minute timeout.",
        )

    # 3. P0: groups.send invalid prompt.submit schema
    if re.search(r'dispatch\s*\(\s*["\']prompt\.submit["\']\s*,\s*\{[^}]*["\']text["\']', ws_txt, re.S):
        add_finding(
            findings, "P0-GROUPS-SEND-SCHEMA", "P0",
            "packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py",
            "groups.send passes invalid 'text' key to prompt.submit",
            "PromptSubmitParams requires 'input_id' and 'prompt'; exception is swallowed so group turns never run.",
        )

    # 4. P0: groups.peer.register drops grant / lacks outbound RoomLink dispatch
    if "groups.peer.register" in ops_txt and "grant" not in ops_txt:
        add_finding(
            findings, "P0-GROUPS-PEER-NO-OUTBOUND", "P0",
            "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_ws_rpc_groups_ops.py",
            "groups.peer.register does not store peer grant or dispatch outbound RoomLink turns",
            "Jaeger cannot host a cross-gateway Group Chat containing a Hermes peer.",
        )

    # 5. P1: RoomLink create_run records history before idempotency check
    create_run_pos = rl_api_txt.find("async def create_run")
    if create_run_pos != -1:
        create_run_body = rl_api_txt[create_run_pos:]
        rec_pos = create_run_body.find("record_room_turn")
        idem_pos = create_run_body.find("if idem in closed_keys")
        if rec_pos != -1 and idem_pos != -1 and rec_pos < idem_pos:
            add_finding(
                findings, "P1-ROOMLINK-HISTORY-DUP", "P1",
                "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_api_roomlink.py",
                "RoomLink create_run records history before idempotency/closed-key checks",
                "Retries and replays duplicate prompts in roomlink_history.",
            )

    # 6. P1: RoomLink closed-key returns wrong 409 error code
    if "admission_conflict" in rl_api_txt and "idempotency_key_conflict" not in rl_api_txt:
        add_finding(
            findings, "P1-ROOMLINK-409-CODE", "P1",
            "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_api_roomlink.py",
            "RoomLink closed-key conflict returns 'admission_conflict' instead of 'idempotency_key_conflict'",
            "Hermes PeerRunsHTTPClient expects 'idempotency_key_conflict' to classify closed-key collisions.",
        )

    # 7. P1: RoomLink runtime bypasses E-Stop / ResourceGovernor
    if rl_rt_txt and "estop" not in rl_rt_txt.lower():
        add_finding(
            findings, "P1-ROOMLINK-NO-ESTOP", "P1",
            "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_roomlink_runtime.py",
            "RoomLink turn execution has no E-Stop or ResourceGovernor check",
            "External peer runs can execute AgentLoop with allow_network=True even when E-Stop is latched.",
        )

    # 8. P1: Golden Rule #5 hardcoded personal name in platform code
    if re.search(r"\bMatthew\b", rl_rt_txt):
        add_finding(
            findings, "P1-HARDCODED-OWNER-NAME", "P1",
            "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_roomlink_runtime.py",
            "Hardcoded personal name found in RoomLink platform prompt addendum",
            "Violates AGENTS.md Golden Rule #5: user identity must come from ~/.jaeger/identity.json.",
        )

    # 9. P1: RoomLink grant refresh checks 'status' instead of 'dispatch'
    if re.search(r"grants/refresh[\s\S]{0,600}status", rl_api_txt) and not re.search(r"grants/refresh[\s\S]{0,600}dispatch", rl_api_txt):
        add_finding(
            findings, "P1-ROOMLINK-REFRESH-SCOPE", "P1",
            "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_api_roomlink.py",
            "RoomLink grants/refresh validates 'status' scope instead of 'dispatch'",
            "A status-only token could refresh and mint dispatch capability.",
        )

    # 10. P1: H23 LAN peers lack hop-cap/loop guard and remote_peer_id mapping
    if peers_txt and "remote_peer_id" not in peers_txt:
        add_finding(
            findings, "P1-PEER-ID-ASYMMETRY", "P1",
            "packages/jaeger-gateway/src/jaeger_gateway/peer_links.py",
            "LAN peer relay lacks remote_peer_id mapping",
            "Outbound relay sends local peer_id in X-Jaeger-Peer-Id, which fails lookup on remote gateways with different generated IDs.",
        )
    if routes_peers_txt and "max_hops" not in routes_peers_txt.lower() and "loop_guard" not in routes_peers_txt.lower():
        add_finding(
            findings, "P1-PEER-NO-LOOP-GUARD", "P1",
            "packages/jaeger-gateway/src/jaeger_gateway/routes_peers.py",
            "External peer inbound route has no hop-count or echo loop guard",
            "Two peers replying to each other can trigger unbounded ping-pong loops.",
        )

    p0 = [f for f in findings if f["severity"] == "P0"]
    p1 = [f for f in findings if f["severity"] == "P1"]
    return {
        "schemaVersion": 1,
        "repo": str(repo),
        "summary": {
            "totalFindings": len(findings),
            "p0Count": len(p0),
            "p1Count": len(p1),
        },
        "findings": findings,
    }


def render_md(report: dict) -> str:
    s = report["summary"]
    lines = [
        "# Jaeger AI ↔ Hermes Agent GroupChat & Peer-Link Automated Audit",
        "",
        f"- **Total Findings:** {s['totalFindings']} (`P0`: **{s['p0Count']}**, `P1`: **{s['p1Count']}**)",
        "",
        "| ID | Sev | File | Finding |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for f in report["findings"]:
        lines.append(f"| `{f['id']}` | **{f['severity']}** | `{f['file']}` | {f['title']} — {f['detail']} |")
    lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Audit Hermes <-> Jaeger groupchat, RoomLink, and bot relay")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--fail-on-p0", action="store_true")
    args = ap.parse_args()

    repo = resolve_repo_dir(args.repo)
    report = run_audit(repo)
    if args.out:
        out_dir = Path(args.out).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "hermes-chat-audit-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        (out_dir / "hermes-chat-audit-report.md").write_text(render_md(report), encoding="utf-8")
        print(f"Wrote Hermes-Jaeger chat audit report to {out_dir}")

    print(json.dumps(report["summary"], indent=2))

    if args.self_test:
        assert (repo / "packages" / "jaeger-gateway").is_dir(), "jaeger-gateway not found"
        assert "totalFindings" in report["summary"]
        print("SELF-TEST PASSED ✓")

    if args.fail_on_p0 and report["summary"]["p0Count"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
