"""Modern dynamic Pill-Bot menu bar icon + native frosted-glass Control Center popover UI for macOS."""
from __future__ import annotations

import json
import math
from typing import Any


def draw_pillbot_status_icon(state: str = 'ready'):
    """Draw a crisp 18x18pt Retina CoreGraphics vector Pill-Bot template icon for the macOS menu bar.

    States:
      - ``ready``:    sculpted Pill-Bot capsule with vertical pill eyes & subtle smile
      - ``thinking``: Pill-Bot with focused eyes + rising thought dots above the dome
      - ``paused``:   calm closed sleeping-arc eyes inside the capsule
      - ``offline``:  hollow capsule outline with neutral dash eyes
      - ``alert``:    Pill-Bot capsule with a top-right alert dot
    """
    import AppKit
    import Foundation

    size = Foundation.NSMakeSize(18.0, 18.0)
    img = AppKit.NSImage.alloc().initWithSize_(size)
    img.lockFocus()
    try:
        ctx = AppKit.NSGraphicsContext.currentContext()
        if ctx is not None:
            ctx.setShouldAntialias_(True)

        black = AppKit.NSColor.blackColor()

        # Capsule body geometry (centered, slight extra top headroom when thinking dots show)
        w = 11.4
        h = 13.8 if state != 'thinking' else 12.2
        x = (18.0 - w) * 0.5
        y = 1.6 if state == 'thinking' else (18.0 - h) * 0.5
        r = w * 0.48
        body_rect = Foundation.NSMakeRect(x, y, w, h)
        body = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(body_rect, r, r)

        if state == 'offline':
            black.setStroke()
            body.setLineWidth_(1.5)
            body.stroke()
            # Flat dash eyes inside hollow outline
            black.setFill()
            for ex in (x + w * 0.30, x + w * 0.70):
                dash = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    Foundation.NSMakeRect(ex - 1.35, y + h * 0.52, 2.7, 1.3), 0.6, 0.6
                )
                dash.fill()
        else:
            black.setFill()
            body.fill()

            # Cut out minimalist Pill-Bot facial features cleanly using DestinationOut (Apple SF Symbol style)
            if ctx is not None:
                ctx.saveGraphicsState()
                ctx.setCompositingOperation_(AppKit.NSCompositingOperationDestinationOut)
            AppKit.NSColor.blackColor().setFill()
            AppKit.NSColor.blackColor().setStroke()

            eye_y = y + h * 0.50
            left_x = x + w * 0.31
            right_x = x + w * 0.69

            if state == 'paused':
                # Closed calm sleeping arcs
                for ex in (left_x, right_x):
                    arc = AppKit.NSBezierPath.bezierPath()
                    arc.setLineWidth_(1.35)
                    arc.setLineCapStyle_(AppKit.NSLineCapStyleRound)
                    arc.moveToPoint_(Foundation.NSMakePoint(ex - 1.5, eye_y + 0.6))
                    arc.curveToPoint_controlPoint1_controlPoint2_(
                        Foundation.NSMakePoint(ex + 1.5, eye_y + 0.6),
                        Foundation.NSMakePoint(ex - 0.6, eye_y - 0.8),
                        Foundation.NSMakePoint(ex + 0.6, eye_y - 0.8),
                    )
                    arc.stroke()
            else:
                # Iconic vertical rounded-pill eyes
                eye_w = 1.85
                eye_h = 3.25 if state != 'thinking' else 2.85
                for ex in (left_x, right_x):
                    erect = Foundation.NSMakeRect(ex - eye_w * 0.5, eye_y - eye_h * 0.35, eye_w, eye_h)
                    epath = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(erect, eye_w * 0.5, eye_w * 0.5)
                    epath.fill()

                # Expressive minimalist mouth cutout
                mouth = AppKit.NSBezierPath.bezierPath()
                mouth.setLineWidth_(1.25)
                mouth.setLineCapStyle_(AppKit.NSLineCapStyleRound)
                my = y + h * 0.28
                if state == 'thinking':
                    # Subtle focused short dash mouth
                    mouth.moveToPoint_(Foundation.NSMakePoint(x + w * 0.40, my))
                    mouth.lineToPoint_(Foundation.NSMakePoint(x + w * 0.60, my))
                else:
                    # Subtle friendly u-smile
                    mouth.moveToPoint_(Foundation.NSMakePoint(x + w * 0.36, my + 0.55))
                    mouth.curveToPoint_controlPoint1_controlPoint2_(
                        Foundation.NSMakePoint(x + w * 0.64, my + 0.55),
                        Foundation.NSMakePoint(x + w * 0.44, my - 0.55),
                        Foundation.NSMakePoint(x + w * 0.56, my - 0.55),
                    )
                mouth.stroke()

            if ctx is not None:
                ctx.restoreGraphicsState()

            # Dynamic state ornaments above the capsule dome
            black.setFill()
            if state == 'thinking':
                for dx, dy, rad in ((5.8, 15.6, 1.05), (9.0, 16.4, 1.25), (12.2, 15.6, 1.05)):
                    dot = AppKit.NSBezierPath.bezierPathWithOvalInRect_(
                        Foundation.NSMakeRect(dx - rad, dy - rad, rad * 2, rad * 2)
                    )
                    dot.fill()
            elif state == 'alert':
                # Crisp status indicator dot at top-right with halo cutout
                if ctx is not None:
                    ctx.saveGraphicsState()
                    ctx.setCompositingOperation_(AppKit.NSCompositingOperationDestinationOut)
                    halo = AppKit.NSBezierPath.bezierPathWithOvalInRect_(Foundation.NSMakeRect(12.2, 12.2, 5.2, 5.2))
                    halo.fill()
                    ctx.restoreGraphicsState()
                dot = AppKit.NSBezierPath.bezierPathWithOvalInRect_(Foundation.NSMakeRect(13.1, 13.1, 3.4, 3.4))
                dot.fill()
    finally:
        img.unlockFocus()
    img.setTemplate_(True)
    return img


def build_popover_payload(actions: Any) -> dict[str, Any]:
    """Assemble a clean, compact live snapshot for the Control-Center menu bar popover."""
    st = actions.status()
    health = getattr(actions.mon, 'health', None) or {}
    routing = health.get('routing') if isinstance(health.get('routing'), dict) else {}
    active_model = str(health.get('model') or routing.get('primary') or '').strip()
    routing_mode = str(routing.get('routing_mode') or 'primary_fallback')
    is_cloud = (
        active_model.endswith((':cloud', '-cloud'))
        or active_model.startswith(('openai/', 'anthropic/', 'gemini/', 'openrouter/'))
    )
    tasks_raw = st.get('tasks') or {}
    running_raw = list(tasks_raw.get('running') or [])
    recent_raw = list(tasks_raw.get('recent') or [])

    # Deduplicate/filter noisy 0s placeholder "Chat request" rows so the popover stays crisp
    running = []
    seen_running = set()
    for item in running_raw:
        title = str(item.get('title') or 'Task').strip()
        step = str(item.get('step') or '').strip()
        elapsed = int(item.get('elapsed_s') or 0)
        if title == 'Chat request' and elapsed == 0 and not step:
            continue
        key = (title, step)
        if key in seen_running:
            continue
        seen_running.add(key)
        running.append({'title': title[:72], 'step': step[:40], 'elapsed_s': elapsed})

    recent = []
    for item in recent_raw[:4]:
        title = str(item.get('title') or 'Task').strip()
        if title and title != 'Chat request':
            recent.append({'title': title[:72], 'status': str(item.get('status') or 'completed')})

    sysmon = st.get('sysmon') or {}
    cur = sysmon.get('current') or {}
    act = sysmon.get('agent_activity') or {}
    droid = st.get('droid_raw') or {}
    uptime_s = float(health.get('uptime_s') or 0)

    def _fmt_up(sec: float) -> str:
        if sec <= 0:
            return ''
        s = int(sec)
        if s < 60:
            return f'{s}s'
        if s < 3600:
            return f'{s // 60}m'
        return f'{s // 3600}h {(s % 3600) // 60}m'

    ai_name = 'Jaeger'
    try:
        from pathlib import Path
        import os
        id_path = Path(os.environ.get('JAEGER_STATE_DIR') or os.environ.get('JAEGER_HOME') or Path.home() / '.jaeger').expanduser() / 'identity.json'
        if id_path.is_file():
            raw_id = json.loads(id_path.read_text(encoding='utf-8'))
            if isinstance(raw_id, dict) and str(raw_id.get('ai_name') or '').strip():
                ai_name = str(raw_id['ai_name']).strip()[:40]
    except Exception:  # noqa: BLE001
        pass

    return {
        'ai_name': ai_name,
        'gateway_up': bool(st.get('gateway_up')),
        'uptime': _fmt_up(uptime_s),
        'version': str(health.get('version') or '1.0.4'),
        'window_visible': bool(actions.is_window_visible()),
        'paused': bool(st.get('paused')),
        'login': bool(st.get('login')),
        'hotkey': str(st.get('hotkey') or 'ctrl-opt-j'),
        'model': active_model.replace(':cloud', '').replace('-cloud', '').split('/')[-1] if active_model else '',
        'model_full': active_model,
        'route_badge': 'Auto' if routing_mode == 'jev' else ('Cloud' if is_cloud else 'Local') if active_model else '',
        'thinking': bool(act.get('thinking')) or len(running) > 0,
        'agent_label': str(act.get('status_label') or ('Thinking' if running else 'Idle')),
        'sys': {
            'available': bool(cur),
            'cpu': round(float(cur.get('cpu_pct') or 0)),
            'gpu': round(float(cur.get('gpu_utilization_pct') or 0)),
            'ram_used': round(float(cur.get('ram_used_gb') or 0), 1),
            'ram_total': round(float(cur.get('ram_total_gb') or 32)),
            'ram_pct': round(float(cur.get('ram_used_pct') or 0)),
            'swap_gb': round(float(cur.get('swap_used_gb') or 0), 1),
            'metal_gb': round(float(cur.get('gpu_in_use_gb') or 0), 1),
            'pressure': str(cur.get('pressure_level') or 'nominal').lower(),
            'thermal': str(cur.get('thermal_state') or 'nominal').title(),
        },
        'droid': {
            'awake': bool(droid.get('awake')),
            'estop': bool(droid.get('estop_latched')),
            'label': (st.get('droid') or ['Droid: Standby'])[0],
            'detail': (st.get('droid') or ['', ''])[1] if len(st.get('droid') or []) > 1 else '',
        },
        'tasks': {'running': running[:3], 'recent': recent[:3]},
        'permissions': dict(st.get('permissions') or {}),
    }


def serialize_popover_payload(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


POPOVER_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<style>
  :root {
    --bg-card: rgba(255, 255, 255, 0.085);
    --bg-card-hover: rgba(255, 255, 255, 0.14);
    --bg-tile-on: rgba(95, 224, 208, 0.18);
    --border: rgba(255, 255, 255, 0.12);
    --border-on: rgba(95, 224, 208, 0.44);
    --text: rgba(255, 255, 255, 0.94);
    --text-dim: rgba(255, 255, 255, 0.56);
    --accent: #5fe0d0;
    --ok: #34d399;
    --warn: #f59e0b;
    --crit: #f87171;
    --bar-bg: rgba(255, 255, 255, 0.11);
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg-card: rgba(20, 28, 42, 0.055);
      --bg-card-hover: rgba(20, 28, 42, 0.10);
      --bg-tile-on: rgba(13, 148, 136, 0.14);
      --border: rgba(20, 28, 42, 0.11);
      --border-on: rgba(13, 148, 136, 0.38);
      --text: rgba(15, 23, 42, 0.92);
      --text-dim: rgba(15, 23, 42, 0.56);
      --accent: #0d9488;
      --ok: #059669;
      --warn: #d97706;
      --crit: #dc2626;
      --bar-bg: rgba(20, 28, 42, 0.10);
    }
  }
  * { box-sizing: border-box; -webkit-user-select: none; user-select: none; }
  html, body {
    margin: 0; padding: 0; background: transparent; color: var(--text);
    font: 12.5px/1.35 -apple-system, BlinkMacSystemFont, "SF Pro Text", sans-serif;
    overflow: hidden;
  }
  .wrap { padding: 12px; display: grid; gap: 9px; }

  /* Header */
  .head { display: flex; align-items: center; gap: 9px; }
  .avatar-chip {
    width: 34px; height: 34px; border-radius: 11px; flex: none;
    display: grid; place-items: center;
    background: radial-gradient(circle at 30% 25%, rgba(95,224,208,0.28), rgba(20,30,48,0.55));
    border: 1px solid var(--border);
  }
  .head-copy { flex: 1; min-width: 0; }
  .head-title { display: flex; align-items: center; gap: 6px; font-weight: 650; font-size: 13.5px; letter-spacing: -0.01em; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--ok); flex: none; }
  .dot.off { background: var(--crit); }
  .dot.warn { background: var(--warn); }
  .dot.pulse { animation: pulse 1.4s ease-in-out infinite; }
  @keyframes pulse { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: .45; transform: scale(.8); } }
  .head-sub {
    font-size: 11px; color: var(--text-dim); margin-top: 1px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .pill-btn {
    border: 1px solid var(--border); background: var(--bg-card); color: var(--text);
    border-radius: 999px; padding: 5px 11px; font: 600 11.5px/1 -apple-system, sans-serif;
    cursor: pointer; transition: background .12s, border-color .12s, transform .08s;
  }
  .pill-btn:hover { background: var(--bg-card-hover); }
  .pill-btn:active { transform: scale(.97); }
  .pill-btn.primary { border-color: var(--border-on); background: var(--bg-tile-on); color: var(--accent); }

  /* Quick Ask spotlight bar */
  .ask-bar {
    width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 8px 11px; border-radius: 11px; border: 1px solid var(--border);
    background: var(--bg-card); color: var(--text-dim); font: 12.5px -apple-system, sans-serif;
    cursor: pointer; transition: background .12s, border-color .12s;
  }
  .ask-bar:hover { background: var(--bg-card-hover); color: var(--text); border-color: var(--border-on); }
  .ask-bar span.k {
    font-size: 10.5px; padding: 2px 6px; border-radius: 6px;
    background: var(--bar-bg); color: var(--text-dim); font-variant-numeric: tabular-nums;
  }

  /* Telemetry card */
  .card {
    border: 1px solid var(--border); background: var(--bg-card);
    border-radius: 12px; padding: 9px 10px; display: grid; gap: 7px;
  }
  .card-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .card-label { font-size: 10.5px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--text-dim); }
  .micro-btn {
    border: 1px solid var(--border); background: transparent; color: var(--text);
    border-radius: 7px; padding: 2px 7px; font: 500 10.5px -apple-system, sans-serif; cursor: pointer;
  }
  .micro-btn:hover { background: var(--bg-card-hover); }
  .micro-btn.warn { border-color: rgba(245, 158, 11, .45); color: var(--warn); }
  .metrics { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .metric { display: grid; gap: 3px; }
  .metric-top { display: flex; justify-content: space-between; font-size: 11px; font-variant-numeric: tabular-nums; }
  .metric-top span { color: var(--text-dim); }
  .metric-top strong { font-weight: 650; }
  .bar { height: 4px; border-radius: 999px; background: var(--bar-bg); overflow: hidden; }
  .bar > i { display: block; height: 100%; border-radius: 999px; background: var(--accent); transition: width .25s ease; }
  .bar > i.warn { background: var(--warn); }
  .bar > i.crit { background: var(--crit); }
  .sys-foot { display: flex; justify-content: space-between; font-size: 10.5px; color: var(--text-dim); font-variant-numeric: tabular-nums; }

  /* Active tasks */
  .task-row {
    display: flex; align-items: center; gap: 7px; padding: 5px 7px; border-radius: 8px;
    background: var(--bar-bg); cursor: pointer; font-size: 11.5px;
  }
  .task-row:hover { background: var(--bg-card-hover); }
  .task-title { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .task-meta { font-size: 10.5px; color: var(--text-dim); flex: none; font-variant-numeric: tabular-nums; }

  /* 2x2 Control Center tile grid */
  .tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .tile {
    border: 1px solid var(--border); background: var(--bg-card); border-radius: 12px;
    padding: 9px 10px; text-align: left; color: var(--text); cursor: pointer;
    display: grid; gap: 3px; transition: background .12s, border-color .12s, transform .08s;
  }
  .tile:hover { background: var(--bg-card-hover); }
  .tile:active { transform: scale(.98); }
  .tile.on { background: var(--bg-tile-on); border-color: var(--border-on); }
  .tile:disabled { opacity: .45; cursor: default; }
  .tile-top { display: flex; align-items: center; justify-content: space-between; font-size: 12px; font-weight: 600; }
  .tile-sub { font-size: 10.5px; color: var(--text-dim); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .tile-mini-row { display: flex; gap: 5px; margin-top: 3px; }

  /* Expandable System & Controls drawer */
  .drawer-toggle {
    width: 100%; display: flex; align-items: center; justify-content: space-between;
    padding: 6px 9px; border-radius: 9px; border: 1px solid transparent;
    background: transparent; color: var(--text-dim); font: 500 11.5px -apple-system, sans-serif;
    cursor: pointer;
  }
  .drawer-toggle:hover { background: var(--bg-card); color: var(--text); }
  .drawer { display: none; gap: 5px; padding-top: 2px; }
  .drawer.open { display: grid; }
  .drawer-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .act-btn {
    border: 1px solid var(--border); background: var(--bg-card); color: var(--text);
    border-radius: 8px; padding: 6px 8px; font: 500 11.5px -apple-system, sans-serif;
    text-align: left; cursor: pointer; display: flex; align-items: center; justify-content: space-between;
  }
  .act-btn:hover { background: var(--bg-card-hover); }
  .perm-row { display: flex; flex-wrap: wrap; gap: 4px; padding-top: 2px; }
  .perm-chip {
    border: 1px solid var(--border); background: var(--bg-card); color: var(--text-dim);
    border-radius: 999px; padding: 3px 8px; font: 10.5px -apple-system, sans-serif; cursor: pointer;
  }
  .perm-chip:hover { color: var(--text); background: var(--bg-card-hover); }
  .perm-chip.ok { border-color: rgba(52, 211, 153, .38); color: var(--ok); }

  /* Footer */
  .foot {
    display: flex; align-items: center; justify-content: space-between;
    padding-top: 4px; border-top: 1px solid var(--border);
    font-size: 11px; color: var(--text-dim);
  }
  .foot-links { display: flex; gap: 8px; }
  .foot-link {
    border: 0; background: none; color: var(--text-dim); padding: 2px 4px;
    font: 500 11px -apple-system, sans-serif; cursor: pointer; border-radius: 5px;
  }
  .foot-link:hover { color: var(--text); background: var(--bg-card); }
  .foot-link.danger:hover { color: var(--crit); }
</style>
</head>
<body>
<div class="wrap" id="root">
  <div class="head">
    <div class="avatar-chip" aria-hidden="true">
      <svg width="20" height="22" viewBox="0 0 20 22" fill="none">
        <rect x="3" y="2" width="14" height="18" rx="7" fill="currentColor" opacity="0.16" stroke="var(--accent)" stroke-width="1.4"/>
        <rect x="6.5" y="8.2" width="2.2" height="3.8" rx="1.1" fill="var(--accent)"/>
        <rect x="11.3" y="8.2" width="2.2" height="3.8" rx="1.1" fill="var(--accent)"/>
        <path d="M8.1 14.3C8.9 15.1 11.1 15.1 11.9 14.3" stroke="var(--accent)" stroke-width="1.35" stroke-linecap="round"/>
      </svg>
    </div>
    <div class="head-copy">
      <div class="head-title">
        <span id="brandTitle">Jaeger AI</span>
        <span class="dot" id="dot"></span>
      </div>
      <div class="head-sub" id="sub">Connecting…</div>
    </div>
    <button class="pill-btn primary" id="winBtn" onclick="send('window.toggle')">Open</button>
  </div>

  <button class="ask-bar" onclick="send('quick_ask')">
    <span id="askLabel">Ask Jaeger anything…</span>
    <span class="k" id="hk">⌃⌥J</span>
  </button>

  <div class="card" id="sysCard" style="display:none">
    <div class="card-head">
      <span class="card-label" id="sysLabel">Mac Studio · Nominal</span>
      <button class="micro-btn" id="freeBtn" onclick="send('system.relieve')">Free RAM</button>
    </div>
    <div class="metrics">
      <div class="metric">
        <div class="metric-top"><span>CPU</span><strong id="mCpu">0%</strong></div>
        <div class="bar"><i id="bCpu" style="width:0%"></i></div>
      </div>
      <div class="metric">
        <div class="metric-top"><span>GPU</span><strong id="mGpu">0%</strong></div>
        <div class="bar"><i id="bGpu" style="width:0%"></i></div>
      </div>
      <div class="metric">
        <div class="metric-top"><span>RAM</span><strong id="mRam">0%</strong></div>
        <div class="bar"><i id="bRam" style="width:0%"></i></div>
      </div>
    </div>
    <div class="sys-foot">
      <span id="sysRamDetail">0 / 32 GB · Swap 0 GB</span>
      <span id="sysAgent">Idle</span>
    </div>
  </div>

  <div class="card" id="taskCard" style="display:none">
    <div class="card-head">
      <span class="card-label" id="taskLabel">Active Work</span>
    </div>
    <div id="taskList" style="display:grid;gap:5px"></div>
  </div>

  <div class="tiles">
    <div class="tile" id="tDroid" onclick="toggleDroid()">
      <div class="tile-top"><span>Droid Camera</span><span id="droidState">Off</span></div>
      <div class="tile-sub" id="droidSub">Parked for privacy</div>
      <div class="tile-mini-row" id="droidExtras" style="display:none">
        <button class="micro-btn" onclick="event.stopPropagation();send('droid.center')">Center</button>
        <button class="micro-btn" onclick="event.stopPropagation();send('open.droid')">View</button>
      </div>
    </div>

    <button class="tile" id="tShell" onclick="send('shell.pause')">
      <div class="tile-top"><span>Shell &amp; Hotkey</span><span id="shellState">Active</span></div>
      <div class="tile-sub" id="shellSub">Ready for commands</div>
    </button>

    <button class="tile" id="tStack" onclick="send('stack.restart_confirm')">
      <div class="tile-top"><span>Gateway</span><span id="stackState">Online</span></div>
      <div class="tile-sub" id="stackSub">Tap to restart stack</div>
    </button>

    <button class="tile" id="tWeb" onclick="send('open.browser')">
      <div class="tile-top"><span>Web UI</span><span>↗</span></div>
      <div class="tile-sub">Open in browser</div>
    </button>
  </div>

  <div>
    <button class="drawer-toggle" onclick="toggleDrawer()">
      <span>More controls &amp; Mac actions</span>
      <span id="chev">▾</span>
    </button>
    <div class="drawer" id="drawer">
      <div class="drawer-grid">
        <button class="act-btn" onclick="send('login.toggle')"><span>Launch at Login</span><span id="loginMark">Off</span></button>
        <button class="act-btn" onclick="send('droid.refresh')"><span>Refresh Camera</span><span>↻</span></button>
        <button class="act-btn" onclick="send('stack.start_confirm')"><span>Start Stack</span><span>▶</span></button>
        <button class="act-btn" onclick="send('stack.stop_confirm')"><span>Stop Stack</span><span>■</span></button>
        <button class="act-btn" onclick="send('mac.lock')"><span>Lock Mac</span><span>⌘⌃Q</span></button>
        <button class="act-btn" onclick="send('mac.display_off')"><span>Display Off</span><span>☾</span></button>
        <button class="act-btn" onclick="send('mac_status')"><span>Mac Status…</span><span>ⓘ</span></button>
        <button class="act-btn" onclick="send('open.droid')"><span>Droid Studio</span><span>↗</span></button>
      </div>
      <div class="perm-row" id="perms"></div>
    </div>
  </div>

  <div class="foot">
    <span id="ver">v1.0.4</span>
    <div class="foot-links">
      <button class="foot-link" onclick="send('reload')">Reload</button>
      <button class="foot-link danger" onclick="send('quit')">Quit</button>
    </div>
  </div>
</div>

<script>
  let state = {};
  let drawerOpen = false;

  function send(action, arg) {
    try {
      window.webkit.messageHandlers.jaeger.postMessage({ type: 'action', action, arg: arg || null });
    } catch (e) {}
  }
  function notifyHeight() {
    requestAnimationFrame(() => {
      const h = Math.ceil(document.getElementById('root').getBoundingClientRect().height);
      try { window.webkit.messageHandlers.jaeger.postMessage({ type: 'resize', height: h }); } catch (e) {}
    });
  }
  function toggleDrawer() {
    drawerOpen = !drawerOpen;
    document.getElementById('drawer').classList.toggle('open', drawerOpen);
    document.getElementById('chev').textContent = drawerOpen ? '▴' : '▾';
    notifyHeight();
  }
  function toggleDroid() {
    if (!state.gateway_up) return;
    send(state.droid && state.droid.awake ? 'droid.sleep' : 'droid.wake');
  }
  function fmtHotkey(spec) {
    return String(spec || 'ctrl-opt-j').toLowerCase()
      .replace('ctrl-', '⌃').replace('opt-', '⌥').replace('cmd-', '⌘').replace('shift-', '⇧')
      .replace('space', 'Space').toUpperCase();
  }
  function barTone(pct, pressure) {
    if (pressure === 'critical' || pct >= 90) return 'crit';
    if (pressure === 'high' || pressure === 'elevated' || pct >= 75) return 'warn';
    return '';
  }

  window.__update = function(d) {
    state = d || {};
    const aiName = String(d.ai_name || 'Jaeger').trim() || 'Jaeger';
    document.getElementById('brandTitle').textContent = aiName.toLowerCase() === 'jaeger' ? 'Jaeger AI' : (aiName + ' · JaegerAI');
    document.getElementById('askLabel').textContent = 'Ask ' + aiName + ' anything…';
    const dot = document.getElementById('dot');
    dot.className = 'dot' + (!d.gateway_up ? ' off' : d.thinking ? ' pulse' : (d.sys && (d.sys.pressure === 'high' || d.sys.pressure === 'critical')) ? ' warn' : '');

    const parts = [];
    if (!d.gateway_up) parts.push('Gateway offline');
    else {
      if (d.route_badge && d.model) parts.push(`${d.route_badge} · ${d.model}`);
      else if (d.model) parts.push(d.model);
      if (d.uptime) parts.push(`up ${d.uptime}`);
    }
    document.getElementById('sub').textContent = parts.join(' · ') || 'Ready';
    document.getElementById('winBtn').textContent = d.window_visible ? 'Hide' : 'Open';
    document.getElementById('hk').textContent = fmtHotkey(d.hotkey);
    document.getElementById('ver').textContent = 'v' + (d.version || '1.0.4');

    // System Monitor
    const sc = document.getElementById('sysCard');
    if (d.sys && d.sys.available) {
      sc.style.display = 'grid';
      const pr = d.sys.pressure || 'nominal';
      document.getElementById('sysLabel').textContent = `Mac Studio · ${pr[0].toUpperCase() + pr.slice(1)}`;
      document.getElementById('mCpu').textContent = d.sys.cpu + '%';
      document.getElementById('mGpu').textContent = d.sys.gpu + '%';
      document.getElementById('mRam').textContent = d.sys.ram_pct + '%';
      const bCpu = document.getElementById('bCpu');
      const bGpu = document.getElementById('bGpu');
      const bRam = document.getElementById('bRam');
      bCpu.style.width = Math.min(100, d.sys.cpu) + '%'; bCpu.className = barTone(d.sys.cpu, 'nominal');
      bGpu.style.width = Math.min(100, d.sys.gpu) + '%'; bGpu.className = barTone(d.sys.gpu, 'nominal');
      bRam.style.width = Math.min(100, d.sys.ram_pct) + '%'; bRam.className = barTone(d.sys.ram_pct, pr);
      document.getElementById('sysRamDetail').textContent = `${d.sys.ram_used}/${d.sys.ram_total} GB · Swap ${d.sys.swap_gb} GB`;
      document.getElementById('sysAgent').textContent = d.agent_label || 'Idle';
      document.getElementById('freeBtn').className = 'micro-btn' + (pr === 'elevated' || pr === 'high' || pr === 'critical' ? ' warn' : '');
    } else {
      sc.style.display = 'none';
    }

    // Active work (only shown when real running tasks exist)
    const tc = document.getElementById('taskCard');
    const running = (d.tasks && d.tasks.running) || [];
    if (running.length > 0) {
      tc.style.display = 'grid';
      document.getElementById('taskLabel').textContent = `Active Work (${running.length})`;
      document.getElementById('taskList').innerHTML = running.map(t =>
        `<div class="task-row" onclick="send('window.show')">
           <span class="dot pulse"></span>
           <span class="task-title">${String(t.title).replace(/[<>&]/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;'}[c]))}</span>
           <span class="task-meta">${t.elapsed_s ? t.elapsed_s + 's' : ''}</span>
         </div>`
      ).join('');
    } else {
      tc.style.display = 'none';
    }

    // Control tiles
    const droid = d.droid || {};
    const tDroid = document.getElementById('tDroid');
    tDroid.classList.toggle('on', Boolean(droid.awake));
    document.getElementById('droidState').textContent = droid.estop ? 'E-Stop' : droid.awake ? 'Awake' : 'Parked';
    document.getElementById('droidSub').textContent = droid.awake ? 'Tap to sleep & park' : 'Tap to wake camera';
    document.getElementById('droidExtras').style.display = droid.awake ? 'flex' : 'none';

    const tShell = document.getElementById('tShell');
    tShell.classList.toggle('on', !d.paused);
    document.getElementById('shellState').textContent = d.paused ? 'Paused' : 'Active';
    document.getElementById('shellSub').textContent = d.paused ? 'Tap to resume' : 'Hotkey & monitors on';

    const tStack = document.getElementById('tStack');
    tStack.classList.toggle('on', Boolean(d.gateway_up));
    document.getElementById('stackState').textContent = d.gateway_up ? 'Online' : 'Offline';
    document.getElementById('stackSub').textContent = d.gateway_up ? (d.uptime ? `Up ${d.uptime} · Restart` : 'Tap to restart') : 'Tap to restart stack';

    document.getElementById('loginMark').textContent = d.login ? 'On ✓' : 'Off';

    const perms = d.permissions || {};
    document.getElementById('perms').innerHTML = Object.entries(perms).map(([k, v]) => {
      const ok = String(v).toLowerCase() === 'allowed' || String(v).toLowerCase() === 'granted';
      const label = k[0].toUpperCase() + k.slice(1);
      return `<button class="perm-chip ${ok ? 'ok' : ''}" onclick="send('settings.open', '${k}')">${label}: ${v}</button>`;
    }).join('');

    notifyHeight();
  };
</script>
</body>
</html>
"""
