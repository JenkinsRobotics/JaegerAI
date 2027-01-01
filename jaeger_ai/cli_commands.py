"""Domain subcommand handlers for jaeger_ai.cli (avatar, tools, skills, cron, channels, remote, autonomy, minecraft, droid, soak)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
import http.client
import logging

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
_BOLD = "\033[1m" if _COLOR else ""
_DIM = "\033[2m" if _COLOR else ""
_CYAN = "\033[36m" if _COLOR else ""
_GREEN = "\033[32m" if _COLOR else ""
_YELLOW = "\033[33m" if _COLOR else ""
_RED = "\033[31m" if _COLOR else ""
_RESET = "\033[0m" if _COLOR else ""

def _cli_mod():
    from . import cli as _c
    return _c

def _cmd_avatar(args: list[str]) -> int:
    from jaeger_avatar import DEFAULT_AVATAR_PORT, DEFAULT_FACE, launch_avatar_app, probe_avatar_link

    face = DEFAULT_FACE
    port = int(os.environ.get("JAEGER_AVATAR_PORT") or DEFAULT_AVATAR_PORT)
    browser = False
    check = False
    no_launch = False
    gif = False
    out_path = "/tmp/lilith_demo.gif"
    it = iter(args)
    for tok in it:
        if tok == "--face":
            face = next(it, DEFAULT_FACE)
        elif tok == "--port":
            port = int(next(it, str(port)))
        elif tok == "--browser":
            browser = True
        elif tok == "--check":
            check = True
        elif tok == "--no-launch":
            no_launch = True
        elif tok == "--gif":
            gif = True
        elif tok == "--out":
            out_path = next(it, out_path)
        elif tok in ("-h", "--help"):
            print(
                "Usage: ./jaeger avatar [--face vita] [--port 8791] [--browser] "
                "[--check [--no-launch]] [--gif [--out /tmp/lilith_demo.gif]]"
            )
            return 0
    if gif:
        script = REPO_ROOT / "dev" / "scripts" / "lilith_demo.py"
        if not script.is_file():
            print(f"{_RED}missing demo script: {script}{_RESET}", file=sys.stderr)
            return 1
        venv_py = Path(os.environ.get("JAEGER_VENV") or (Path.home() / ".jaeger" / "venv")) / "bin" / "python"
        py = str(venv_py) if venv_py.is_file() else sys.executable
        print(f"{_DIM}running {script.name}...{_RESET}")
        return subprocess.run([py, str(script)], check=False, cwd=str(REPO_ROOT)).returncode
    if check:
        try:
            result = probe_avatar_link(face=face, port=port, browser=browser, launch_if_needed=not no_launch)
        except (FileNotFoundError, TimeoutError, RuntimeError) as exc:
            print(f"{_YELLOW}{exc}{_RESET}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2))
        return 0 if result.get("serving") else 1
    try:
        url = launch_avatar_app(face=face, port=port, browser=browser)
        print(f"{_GREEN}Living Avatar running:{_RESET} {url}")
        if browser:
            print(f"{_DIM}  serving only (no window); open the URL in a browser{_RESET}")
        return 0
    except FileNotFoundError as exc:
        print(f"{_YELLOW}{exc}{_RESET}", file=sys.stderr)
        print("Clone sibling JaegerAvatar or set JAEGER_AVATAR_HOME=/path/to/JaegerAvatar.", file=sys.stderr)
        return 1
    except TimeoutError as exc:
        print(f"{_RED}{exc}{_RESET}", file=sys.stderr)
        return 1


def _cmd_tools(args: list[str]) -> int:
    q = " ".join(args).strip().lower()
    tools = _cli_mod()._api_json("GET", "/v1/tools").get("tools") or []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for t in tools:
        hay = f"{t.get('name', '')} {t.get('description', '')} {t.get('source', '')}".lower()
        if q and q not in hay:
            continue
        grouped.setdefault(str(t.get("source") or "builtin"), []).append(t)
    total = sum(len(v) for v in grouped.values())
    print(f"{_BOLD}Enabled Tools ({total}){_RESET}")
    for src in sorted(grouped):
        print(f"  {_CYAN}{src}{_RESET}")
        for t in sorted(grouped[src], key=lambda x: x.get("name", "")):
            ro = "ro" if t.get("read_only") else "rw"
            print(f"    {_GREEN}✓{_RESET} {t['name']} [{ro}] — {str(t.get('description') or '')[:90]}")
    return 0


def _cmd_skills(args: list[str]) -> int:
    q = " ".join(args).strip().lower()
    skills = _cli_mod()._api_json("GET", "/v1/skills").get("skills") or []
    shown = [s for s in skills if not q or q in str(s.get("name", "")).lower()]
    print(f"{_BOLD}Discovered Skills ({len(shown)}){_RESET}")
    for s in shown:
        print(f"  {_GREEN}✓{_RESET} {s['name']} [{s.get('security_verdict', 'safe')}] — {s['path']}")
    return 0


def _resolve_cli_dispatch_session_id() -> str:
    try:
        rows = _cli_mod()._api_json("GET", "/v1/sessions").get("sessions") or []
        for r in rows:
            if isinstance(r, dict) and r.get("is_dispatch"):
                sid = str(r.get("session_id") or "").strip()
                if sid:
                    return sid
    except (OSError, http.client.HTTPException, ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RuntimeError, ImportError) as exc:
        logger.debug("_resolve_cli_dispatch_session_id: %s: %s", type(exc).__name__, exc)
    return "sess_jaeger_chat"


def _cmd_cron(args: list[str]) -> int:
    sub = args[0] if args else "list"
    sid = _resolve_cli_dispatch_session_id()
    if sub == "list":
        jobs = _cli_mod()._api_json("GET", f"/v1/sessions/{sid}/jobs").get("jobs") or []
        print(f"{_BOLD}Scheduled Jobs ({len(jobs)}){_RESET}")
        for j in jobs:
            sched = j.get("cron_expr") or (f"every {j.get('interval_s')}s" if j.get("interval_s") else "one-shot")
            print(f"  [{j['status']}] {j['job_id']} ({sched}) series={j.get('series_id') or '-'} — {str(j.get('prompt') or '')[:80]}")
        return 0
    if sub == "add" and len(args) >= 3:
        cron_expr, prompt = args[1], " ".join(args[2:]).strip()
        res = _cli_mod()._api_json("POST", f"/v1/sessions/{sid}/jobs", {"cron_expr": cron_expr, "prompt": prompt})
        job = res.get("job") or {}
        print(f"{_GREEN}Scheduled:{_RESET} {job.get('job_id')} (series={job.get('series_id')}, cron={job.get('cron_expr')})")
        return 0
    if sub in ("pause", "resume", "cancel") and len(args) >= 2:
        target = args[1]
        if target.startswith("series_"):
            status_map = {"pause": "paused", "resume": "active", "cancel": "cancelled"}
            res = _cli_mod()._api_json("PATCH", f"/v1/sessions/{sid}/job-series/{target}", {"status": status_map[sub]})
            print(json.dumps(res, indent=2))
            return 0
        if sub == "cancel":
            res = _cli_mod()._api_json("POST", f"/v1/sessions/{sid}/jobs/{target}/cancel", {})
            print(json.dumps(res, indent=2))
            return 0
    print("Usage: ./jaeger cron [list | add \"<5-field-cron>\" \"<prompt>\" | pause <series_id> | resume <series_id> | cancel <job_or_series_id>]")
    return 2


def _cmd_channels(args: list[str]) -> int:
    sub = args[0] if args else "status"
    if sub == "status":
        data = _cli_mod()._api_json("GET", "/v1/channels/status")
        print(json.dumps({"channels": data.get("channels"), "config": data.get("config"), "ingress": data.get("ingress")}, indent=2))
        return 0
    if sub == "setup":
        state_dir = Path(os.environ.get("JAEGER_STATE_DIR") or (Path.home() / ".jaeger")).expanduser().resolve()
        cfg_path = state_dir / "channels.json"
        existing = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
        print(f"{_BOLD}{_CYAN}Jaeger Channels Setup Wizard{_RESET} ({cfg_path})")
        print("Leave any prompt blank to skip. Restart Gateway after saving (`./jaeger stack down gateway && ./jaeger stack up gateway`).\n")
        tg_tok = input("Telegram Bot Token: ").strip()
        if tg_tok:
            tg_chats = [c.strip() for c in input("Telegram Allowed Chat IDs (comma-separated): ").split(",") if c.strip()]
            existing["telegram"] = {"enabled": True, "bot_token": tg_tok, "allowed_chat_ids": tg_chats, "poll_inbound": True, "auto_reply_owner": False}
        dc_hook = input("Discord Webhook URL (or leave blank): ").strip()
        if dc_hook:
            existing["discord"] = {"enabled": True, "webhook_url": dc_hook}
        sl_hook = input("Slack Webhook URL (or leave blank): ").strip()
        if sl_hook:
            existing["slack"] = {"enabled": True, "webhook_url": sl_hook}
        im_ans = input("Enable macOS iMessage adapter? [y/N]: ").strip().lower()
        if im_ans in ("y", "yes"):
            existing["imessage"] = {"enabled": True}
        state_dir.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
        print(f"{_GREEN}Saved channel configuration to {cfg_path}{_RESET}")
        return 0
    print("Usage: ./jaeger channels [status | setup]")
    return 2


def _cmd_remote(args: list[str]) -> int:
    sub = args[0] if args else "list"
    if sub == "list":
        hosts = _cli_mod()._api_json("GET", "/v1/remote/hosts").get("hosts") or []
        print(f"{_BOLD}Allowlisted SSH Hosts ({len(hosts)}){_RESET}")
        for h in hosts:
            target = f"{h['user']}@{h['hostname']}" if h.get("user") else h["hostname"]
            print(f"  {_GREEN}✓{_RESET} {h['alias']} -> {target}:{h.get('port', 22)} (enabled={h.get('enabled')})")
        return 0
    if sub == "add" and len(args) >= 3:
        alias, hostname = args[1], args[2]
        user, port = "", 22
        it = iter(args[3:])
        for tok in it:
            if tok == "--user":
                user = next(it, "")
            elif tok == "--port":
                port = int(next(it, "22"))
        res = _cli_mod()._api_json("PUT", f"/v1/remote/hosts/{alias}", {"hostname": hostname, "user": user, "port": port, "enabled": True})
        print(f"{_GREEN}Saved remote host:{_RESET} {json.dumps(res.get('host'))}")
        return 0
    if sub == "remove" and len(args) >= 2:
        res = _cli_mod()._api_json("DELETE", f"/v1/remote/hosts/{args[1]}")
        print(json.dumps(res))
        return 0
    print("Usage: ./jaeger remote [list | add <alias> <hostname> [--user u] [--port 22] | remove <alias>]")
    return 2


def _cmd_autonomy(args: list[str]) -> int:
    sub = args[0] if args else "status"
    if sub == "status":
        data = _cli_mod()._api_json("GET", "/v1/cognition/actions?limit=5")
        st = data.get("status") or {}
        cfg = st.get("config") or {}
        dr = st.get("drives") or {}
        print(f"{_BOLD}{_CYAN}Jaeger Autonomous Self-Actions{_RESET}")
        print(f"  Enabled:    {'ON' if cfg.get('enabled') else 'OFF'} · Cooldown: {cfg.get('cooldown_s')}s · Cap: {st.get('actions_last_hour', 0)}/{cfg.get('max_actions_per_hour')}/hr")
        print(f"  Drives:     curiosity={dr.get('curiosity')} momentum={dr.get('goal_momentum')} social={dr.get('social')} energy={dr.get('energy')}")
        print(f"  Next turn:  in {st.get('next_eligible_in_s', 0)}s")
        for act in data.get("actions") or []:
            print(f"  • [{act['kind']}] {act['summary'][:90]}")
        return 0
    if sub in ("on", "off"):
        res = _cli_mod()._api_json("POST", "/v1/cognition/autonomy", {"enabled": sub == "on"})
        print(f"{_GREEN}Autonomy {'enabled' if sub == 'on' else 'paused'}.{_RESET} ({json.dumps(res.get('status', {}).get('config'))})")
        return 0
    if sub == "step":
        res = _cli_mod()._api_json("POST", "/v1/cognition/autonomy", {"trigger_now": True}, timeout=60.0)
        print(json.dumps(res.get("triggered"), indent=2))
        return 0
    if sub == "log":
        actions = _cli_mod()._api_json("GET", "/v1/cognition/actions?limit=20").get("actions") or []
        print(f"{_BOLD}Initiative Journal ({len(actions)}){_RESET}")
        for act in actions:
            print(f"  [{act['status']}] {act['kind']} — {act['summary']}")
        return 0
    if sub == "elevated":
        mode = args[1] if len(args) >= 2 else "status"
        if mode in ("on", "off"):
            res = _cli_mod()._api_json("POST", "/v1/cognition/autonomy", {"elevated": mode == "on"})
            print(f"{_GREEN}Elevated mode:{_RESET} {json.dumps(res.get('execution_mode'))}")
            return 0
        health = _cli_mod()._api_json("GET", "/health")
        print(json.dumps({"elevated": health.get("elevated", False), "sandbox": health.get("sandbox")}, indent=2))
        return 0
    print("Usage: ./jaeger autonomy [status | on | off | step | log | elevated [on|off|status]]")
    return 2


def _cmd_minecraft(args: list[str]) -> int:
    sub = args[0] if args else "status"
    if sub == "status":
        mc = _cli_mod()._api_json("GET", "/v1/embodiment/status").get("minecraft") or {}
        print(json.dumps(mc, indent=2))
        return 0
    if sub == "connect":
        body: dict[str, Any] = {"action": "connect", "params": {}}
        if len(args) >= 2:
            body["params"]["host"] = args[1]
        if len(args) >= 3:
            body["params"]["port"] = int(args[2])
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", body, timeout=45.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "disconnect":
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "disconnect", "params": {}})
        print(json.dumps(res, indent=2))
        return 0
    if sub == "goal" and len(args) >= 2:
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "set_goal", "params": {"goal": " ".join(args[1:])}})
        print(json.dumps(res, indent=2))
        return 0
    if sub == "follow" and len(args) >= 2:
        dist = int(args[2]) if len(args) >= 3 and args[2].isdigit() else 3
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "follow_player", "params": {"player": args[1], "distance": dist}}, timeout=30.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "come" and len(args) >= 2:
        dist = int(args[2]) if len(args) >= 3 and args[2].isdigit() else 3
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "go_to_player", "params": {"player": args[1], "distance": dist}}, timeout=45.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "give" and len(args) >= 3:
        cnt = int(args[3]) if len(args) >= 4 and args[3].isdigit() else 1
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "give_to_player", "params": {"player": args[1], "item": args[2], "count": cnt}}, timeout=45.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "eat":
        item = args[1] if len(args) >= 2 else ""
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "eat", "params": {"item": item}}, timeout=20.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "sleep":
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "go_to_bed", "params": {}}, timeout=30.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "stop":
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "stop_actions", "params": {}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "mode" and len(args) >= 3:
        enabled = args[2].lower() in ("on", "true", "1", "yes")
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "set_mode", "params": {"mode": args[1], "enabled": enabled}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "chat" and len(args) >= 2:
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "chat", "params": {"message": " ".join(args[1:])}}, timeout=20.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "inbox":
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "read_chat", "params": {}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "players":
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "nearby_players", "params": {}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "save" and len(args) >= 2:
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "save_location", "params": {"name": args[1], "notes": " ".join(args[2:])}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "places":
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "list_locations", "params": {}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0
    if sub == "goto" and len(args) >= 2:
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "goto_location", "params": {"name": args[1]}}, timeout=45.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "guard":
        radius = int(args[1]) if len(args) >= 2 and args[1].isdigit() else 10
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "guard_area", "params": {"radius": radius}}, timeout=20.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "build" and len(args) >= 2:
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "build_blueprint", "params": {"blueprint": args[1]}}, timeout=60.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "join":
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "join_guide", "params": {}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0
    if sub == "lan" and len(args) >= 2:
        enabled = args[1].lower() in ("on", "true", "1", "yes")
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "lan_broadcast", "params": {"enabled": enabled}}, timeout=15.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if sub == "step" and len(args) >= 2:
        res = _cli_mod()._api_json("POST", "/v1/embodiment/minecraft/act", {"action": "step", "params": {"code": " ".join(args[1:])}}, timeout=60.0)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    print(
        "Usage: ./jaeger minecraft [status | connect [host] [port] | disconnect | goal \"<goal>\" | "
        "follow <player> [dist] | come <player> | give <player> <item> [count] | eat [item] | "
        "sleep | guard [radius] | build <shelter|monument|farm|town_hall> | save <name> | places | "
        "goto <name> | join | lan <on|off> | stop | mode <name> <on|off> | chat \"<msg>\" | inbox | players | step \"<js>\"]"
    )
    return 2



def _cmd_droid(rest: list[str]) -> int:
    sub = rest[0] if rest else "status"
    as_json = "--json" in rest
    if sub == "sim":
        from jaeger_hardware import (
            ChassisProfile,
            DeviceRegistry,
            MobilityController,
            PowerManager,
            SafetySupervisorDaemon,
            SimulatedAnimatronicBustDriver,
            SimulatedDiffDriveDriver,
            SimulatedPowerDriver,
        )
        from jaeger_droid import ExpressionSynchronizer

        profile_path = REPO_ROOT / "examples" / "chassis" / "simulated-droid.yaml"
        profile = ChassisProfile.load(profile_path) if profile_path.is_file() else ChassisProfile()
        reg = DeviceRegistry(profile=profile)
        sup = SafetySupervisorDaemon(watchdog_timeout_s=0.25)
        bust = SimulatedAnimatronicBustDriver(device_id="sim_bust_0")
        base = SimulatedDiffDriveDriver(device_id="sim_mobility_0")
        sup.register_actuator(bust)
        sup.register_mobility(base)
        sup.arm(source="operator")
        sup.heartbeat(source="cli_sim")
        expr = ExpressionSynchronizer(supervisor=sup, device_id="sim_bust_0")
        expr.doa.update(18.0, speech_detected=True, confidence=0.95)
        expr.blender.set_gaze_offset(pan_deg=expr.doa.active_gaze_pan_deg() or 0.0)
        expr.blender.set_speech_rms(0.45)
        pose_rec = expr.blender.step(force=True)
        mob = MobilityController(supervisor=sup, driver=base)
        move_rec = mob.command_twist(0.25, 0.0)
        veto = mob.update_proximity(min_distance_m=0.2)
        pwr = PowerManager(driver=SimulatedPowerDriver(percent=78.0, watts_draw=45.0, usable_wh=600.0))
        summary = {
            "ok": bool(pose_rec and pose_rec.ok and move_rec.ok and veto.get("vetoed")),
            "profile": profile.profile_name,
            "devices": len(reg.list_devices()),
            "bust_confirmed": bool(pose_rec and pose_rec.confirmed_pose),
            "reflex_veto_ms": veto.get("latency_ms"),
            "power_tier": pwr.sample().tier.value,
        }
        if as_json:
            print(json.dumps(summary, indent=2))
        else:
            print(f"Droid OS Simulation Self-Test: {'PASS' if summary['ok'] else 'FAIL'}")
            print(f"  Profile : {summary['profile']} ({summary['devices']} devices)")
            print(f"  Bust HAL: pose_confirmed={summary['bust_confirmed']} · DoA gaze={expr.doa.active_gaze_pan_deg()} deg")
            print(f"  Mobility: reflexive obstacle halt in {summary['reflex_veto_ms']} ms")
            print(f"  Power   : tier={summary['power_tier']}")
        return 0 if summary["ok"] else 1
    if sub == "doctor":
        checks: dict[str, bool] = {}
        for mod in (
            "jaeger_contracts",
            "jaeger_hardware",
            "jaeger_droid",
            "jaeger_vision",
            "jaeger_cognition",
            "jaeger_protocols",
            "jaeger_orchestration",
            "jaeger_authority",
        ):
            try:
                __import__(mod)
                checks[mod] = True
            except Exception as exc:  # noqa: BLE001
                # Diagnostic boundary: any module-initialization error marks this module as failed.
                logger.exception("Module import check failed for %s", mod)
                checks[mod] = False
        out = {"ok": all(checks.values()), "modules": checks}
        if as_json:
            print(json.dumps(out, indent=2))
        else:
            print(f"Droid OS Doctor: {'ALL GREEN' if out['ok'] else 'ISSUES FOUND'}")
            for k, v in checks.items():
                print(f"  {k:<24} {'OK' if v else 'MISSING'}")
        return 0 if out["ok"] else 1
    if sub == "estop":
        reason = " ".join(a for a in rest[1:] if a != "--json").strip() or "cli_estop"
        res = _cli_mod()._api_json("POST", "/v1/system/estop", {"active": True, "reason": reason})
        print(json.dumps(res, indent=2) if as_json else f"E-Stop LATCHED ({reason}).")
        return 0
    if sub == "release-estop":
        res = _cli_mod()._api_json("POST", "/v1/system/estop", {"active": False, "reason": "cli_operator_release"})
        print(json.dumps(res, indent=2) if as_json else "E-Stop released (actuators remain DISARMED).")
        return 0
    if sub == "arm":
        res = _cli_mod()._api_json("POST", "/v1/safety/arm", {"reason": "cli_operator_arm"})
        print(json.dumps(res, indent=2) if as_json else f"Safety arm: {res.get('armed')}")
        return 0
    if sub == "disarm":
        res = _cli_mod()._api_json("POST", "/v1/safety/disarm", {"reason": "cli_operator_disarm"})
        print(json.dumps(res, indent=2) if as_json else f"Safety disarmed (armed={res.get('armed')}).")
        return 0
    if sub == "status":
        safety = _cli_mod()._api_json("GET", "/v1/safety")
        power = _cli_mod()._api_json("GET", "/v1/power")
        devices = _cli_mod()._api_json("GET", "/v1/devices")
        hive = _cli_mod()._api_json("GET", "/v1/hive/status")
        combined = {"safety": safety, "power": power, "devices": devices, "hive": hive}
        if as_json:
            print(json.dumps(combined, indent=2))
            return 0
        print("JaegerAI Droid OS Status")
        print(f"  Safety : estop={'LATCHED' if safety.get('estop_engaged') else 'CLEAR'} · armed={safety.get('armed')} · epoch={safety.get('arm_epoch')}")
        print(f"  Power  : tier={power.get('tier', 'unknown')} · known={power.get('telemetry_known')} · pct={power.get('percent')}")
        print(f"  Devices: {devices.get('ready_count', 0)}/{devices.get('device_count', 0)} ready ({(devices.get('profile') or {}).get('profile_name', 'default')})")
        print(f"  Hive   : node={(hive.get('identity') or {}).get('node_id', 'local')} · peers={hive.get('active_peer_count', 0)}")
        return 0
    print("Usage: ./jaeger droid [status | doctor | estop [reason] | release-estop | arm | disarm | sim] [--json]")
    return 2


def _cmd_soak(rest: list[str]) -> int:
    as_json = "--json" in rest
    if "--reset" in rest:
        data = _cli_mod()._api_json("POST", "/v1/system/soak/reset", {})
        rep = data.get("report") or data
    else:
        rep = _cli_mod()._api_json("GET", "/v1/system/soak")
    if as_json:
        print(json.dumps(rep, indent=2))
        return 0
    verdict = rep.get("verdict", "UNKNOWN")
    gates = rep.get("gates") or {}
    print(f"JaegerAI 168-Hour Stability Soak  [{verdict}]")
    print(f"  Progress : {rep.get('elapsed_hours', 0)}h / {rep.get('target_hours', 168)}h ({rep.get('progress_pct', 0)}%)  |  Samples: {rep.get('samples', 0)}  |  Restarts: {rep.get('restarts_observed', 0)}")
    ram = gates.get("ram_within_32gb") or {}
    turns = gates.get("turn_success_99pct") or {}
    jobs = gates.get("job_completion_95pct") or {}
    stuck = gates.get("zero_stuck_tasks") or {}

    def rate(gate):
        pct = gate.get("rate_pct")
        if pct is None:
            return "PENDING, no observations"
        return f"{'PASS' if gate.get('ok') else 'FAIL'}  {pct}%"

    ram_status = "PENDING" if "ram_within_32gb" in rep.get("pending_gates", []) else "PASS" if ram.get("ok") else "FAIL"
    print(f"  RAM      : {ram_status}  current={ram.get('current_gb', 0)} GB  peak={ram.get('peak_gb', 0)} GB  (budget <= {ram.get('budget_gb', 32)} GB)")
    print(f"  Turns    : {rate(turns)} ({turns.get('calls_24h', 0)} calls / {turns.get('errors_24h', 0)} err in 24h)  p50={rep.get('p50_latency_ms', 0)}ms  p95={rep.get('p95_latency_ms', 0)}ms")
    print(f"  Jobs     : {rate(jobs)} ({jobs.get('done_24h', 0)} done / {jobs.get('failed_24h', 0)} failed in 24h)")
    print(f"  Stuck    : {'PASS' if stuck.get('ok') else 'FAIL'}  current={stuck.get('current_stuck', 0)}  peak={stuck.get('peak_stuck', 0)}")
    if rep.get("pending_gates"):
        print(f"  Pending observations for {', '.join(rep['pending_gates'])}")
    if rep.get("failing_gates"):
        print(f"  Attention: {', '.join(rep['failing_gates'])}")
    return 0


