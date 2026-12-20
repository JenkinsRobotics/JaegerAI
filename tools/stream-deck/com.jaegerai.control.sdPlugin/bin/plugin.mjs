#!/usr/bin/env node
// Native zero-dependency Elgato Stream Deck SDK v2 plugin for Jaeger AI (Node 20+).
// Real-time 8 fps animated OLED-style physical Droid Mode interface:
//   - Live pulsing iris / thinking radar ring on WAKE (Droid Mode)
//   - Real-time 5-bar audio equalizer driven by live mic_rms / vad_state / speaking
//   - Live camera scanning reticle + object/face counters on CAM & VISION
//   - Live circular RAM gauge + scrolling GPU sparkline on SYS MON
//   - Column-synchronized animation phase across adjacent Stream Deck buttons

import crypto from 'node:crypto';
import net from 'node:net';

function createLoopbackWebSocket(port) {
  if (typeof globalThis.WebSocket === 'function') {
    return new globalThis.WebSocket(`ws://127.0.0.1:${port}`);
  }
  const listeners = { open: [], message: [], close: [], error: [] };
  const ws = {
    OPEN: 1,
    readyState: 0,
    addEventListener(type, fn) {
      if (listeners[type]) listeners[type].push(fn);
    },
    send(text) {
      if (ws.readyState !== 1) return;
      const payload = Buffer.from(String(text), 'utf8');
      const mask = crypto.randomBytes(4);
      let header;
      if (payload.length < 126) {
        header = Buffer.alloc(6);
        header[0] = 0x81;
        header[1] = 0x80 | payload.length;
        mask.copy(header, 2);
      } else if (payload.length < 65536) {
        header = Buffer.alloc(8);
        header[0] = 0x81;
        header[1] = 0x80 | 126;
        header.writeUInt16BE(payload.length, 2);
        mask.copy(header, 4);
      } else {
        header = Buffer.alloc(14);
        header[0] = 0x81;
        header[1] = 0x80 | 127;
        header.writeBigUInt64BE(BigInt(payload.length), 2);
        mask.copy(header, 10);
      }
      const masked = Buffer.allocUnsafe(payload.length);
      for (let i = 0; i < payload.length; i += 1) masked[i] = payload[i] ^ mask[i & 3];
      sock.write(Buffer.concat([header, masked]));
    },
  };
  const emit = (type, ev) => {
    for (const fn of listeners[type] || []) {
      try {
        fn(ev);
      } catch (err) {
        console.error('[jaeger-deck-plugin] listener error:', err);
      }
    }
  };
  const key = crypto.randomBytes(16).toString('base64');
  let upgraded = false;
  let buf = Buffer.alloc(0);
  let fragChunks = [];

  function sendPong(payload) {
    const mask = crypto.randomBytes(4);
    const len = Math.min(payload.length, 125);
    const hdr = Buffer.alloc(6);
    hdr[0] = 0x8a;
    hdr[1] = 0x80 | len;
    mask.copy(hdr, 2);
    const masked = Buffer.allocUnsafe(len);
    for (let i = 0; i < len; i += 1) masked[i] = payload[i] ^ mask[i & 3];
    sock.write(Buffer.concat([hdr, masked]));
  }

  const sock = net.createConnection({ host: '127.0.0.1', port: Number(port) }, () => {
    sock.write(
      `GET / HTTP/1.1\r\n` +
      `Host: 127.0.0.1:${port}\r\n` +
      `Upgrade: websocket\r\n` +
      `Connection: Upgrade\r\n` +
      `Sec-WebSocket-Key: ${key}\r\n` +
      `Sec-WebSocket-Version: 13\r\n\r\n`
    );
  });

  sock.on('data', (chunk) => {
    buf = Buffer.concat([buf, chunk]);
    if (!upgraded) {
      const idx = buf.indexOf('\r\n\r\n');
      if (idx === -1) return;
      const head = buf.subarray(0, idx).toString('utf8');
      buf = buf.subarray(idx + 4);
      if (!head.startsWith('HTTP/1.1 101')) {
        ws.readyState = 3;
        emit('error', new Error(`WebSocket upgrade failed: ${head.split('\r\n')[0]}`));
        sock.destroy();
        return;
      }
      upgraded = true;
      ws.readyState = 1;
      emit('open', {});
    }
    while (buf.length >= 2) {
      const b0 = buf[0];
      const b1 = buf[1];
      const fin = Boolean(b0 & 0x80);
      const opcode = b0 & 0x0f;
      const masked = Boolean(b1 & 0x80);
      let len = b1 & 0x7f;
      let offset = 2;
      if (len === 126) {
        if (buf.length < 4) return;
        len = buf.readUInt16BE(2);
        offset = 4;
      } else if (len === 127) {
        if (buf.length < 10) return;
        len = Number(buf.readBigUInt64BE(2));
        offset = 10;
      }
      if (masked) offset += 4;
      if (buf.length < offset + len) return;
      let payload = buf.subarray(offset, offset + len);
      if (masked) {
        const m = buf.subarray(offset - 4, offset);
        const unmasked = Buffer.allocUnsafe(len);
        for (let i = 0; i < len; i += 1) unmasked[i] = payload[i] ^ m[i & 3];
        payload = unmasked;
      }
      buf = buf.subarray(offset + len);
      if (opcode === 0x8) {
        ws.readyState = 3;
        sock.end();
        emit('close', {});
        return;
      }
      if (opcode === 0x9) {
        sendPong(payload);
        continue;
      }
      if (opcode === 0x1 || opcode === 0x0) {
        fragChunks.push(payload);
        if (fin) {
          const data = Buffer.concat(fragChunks).toString('utf8');
          fragChunks = [];
          emit('message', { data });
        }
      }
    }
  });

  sock.on('error', (err) => emit('error', err));
  sock.on('close', () => {
    ws.readyState = 3;
    emit('close', {});
  });
  return ws;
}

const ACTION_MAP = {
  'com.jaegerai.control.wake-ritual': 'droid.wake_ritual',
  'com.jaegerai.control.mode-cycle': 'mode.cycle',
  'com.jaegerai.control.headlights': 'droid.headlights_toggle',
  'com.jaegerai.control.sleep-mode': 'droid.sleep_mode',
  'com.jaegerai.control.duplex': 'duplex.toggle',
  'com.jaegerai.control.camera': 'droid.camera_toggle',
  'com.jaegerai.control.webui': 'webui.toggle',
  'com.jaegerai.control.live-vision': 'droid.live_vision_toggle',
  'com.jaegerai.control.sysmon': 'system.status',
  'com.jaegerai.control.interrupt': 'voice.interrupt',
  'com.jaegerai.control.daily-brief': 'daily.brief',
  'com.jaegerai.control.look-now': 'droid.look_now',
  'com.jaegerai.control.snap-note': 'droid.snap_note',
  'com.jaegerai.control.look-left': 'droid.look_left',
  'com.jaegerai.control.center': 'droid.center',
  'com.jaegerai.control.look-right': 'droid.look_right',
  'com.jaegerai.control.track': 'droid.track_toggle',
  'com.jaegerai.control.watch': 'watch.toggle',
  'com.jaegerai.control.recap': 'watch.recap',
  'com.jaegerai.control.estop': 'estop.toggle',
};

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    if (argv[i].startsWith('-') && i + 1 < argv.length) {
      out[argv[i].replace(/^-+/, '')] = argv[++i];
    }
  }
  return out;
}

const CANDIDATES = process.env.JAEGER_DECK_URL
  ? [process.env.JAEGER_DECK_URL.replace(/\/+$/, '')]
  : ['http://127.0.0.1:33418', 'http://127.0.0.1:8799', 'http://127.0.0.1:8798', 'http://127.0.0.1:8788'];

let activeBase = CANDIDATES[0];
let latestState = null;
let gpuHistory = [10, 12, 11, 14, 12, 13, 12, 12];
let tick = 0;
const lastFrameByContext = new Map();

async function resolveBase() {
  for (const base of CANDIDATES) {
    try {
      const r = await fetch(`${base}/deck/state`, { signal: AbortSignal.timeout(650) });
      if (r.ok) {
        activeBase = base;
        return base;
      }
    } catch {
      // try next loopback port
    }
  }
  return activeBase;
}

async function pollDeckState() {
  try {
    const base = await resolveBase();
    const r = await fetch(`${base}/deck/state`, { signal: AbortSignal.timeout(1500) });
    if (!r.ok) return;
    const data = await r.json();
    latestState = data;
    const gpu = Math.max(0, Math.min(100, Number(data?.resources?.gpu_pct || 0)));
    gpuHistory = [...gpuHistory.slice(-7), gpu];
  } catch {
    // keep last known state briefly
  }
}

async function postDeckAction(action) {
  const base = await resolveBase();
  const r = await fetch(`${base}/deck/action`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Jaeger': '1' },
    body: JSON.stringify({ action }),
    signal: AbortSignal.timeout(15000),
  });
  return r.json().catch(() => ({ ok: r.ok }));
}

function esc(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function toDataUri(svg) {
  return `data:image/svg+xml;base64,${Buffer.from(svg, 'utf8').toString('base64')}`;
}

function renderWakeTile(state, frame, col) {
  const awake = Boolean(state.droid_awake);
  const quiet = !awake && Boolean(state.quiet_hours) && !state.deck_wallpaper_visible;
  const thinking = Boolean(state.resources?.thinking);
  const speaking = Boolean(state.speaking);
  const unit = state.unit_id || state.ai_name || 'JAEGER';
  const accent = speaking ? '#38bdf8' : thinking ? '#a855f7' : awake ? '#10b981' : quiet ? '#334155' : '#38bdf8';
  const phase = frame * 0.45 + col * 0.6;
  const pulseR = awake ? (22 + Math.sin(phase) * (speaking ? 5.5 : 3.0)).toFixed(1) : quiet ? '16.0' : '19.0';
  const spin = (frame * 24) % 360;
  const arc = (awake || thinking)
    ? `<g transform="rotate(${spin} 72 64)"><circle cx="72" cy="64" r="31" fill="none" stroke="${accent}" stroke-width="3.5" stroke-dasharray="48 148" stroke-linecap="round"/></g>`
    : '';
  const bg = awake ? '#0a191a' : quiet ? '#000000' : 'rgba(6, 11, 18, 0.78)';
  const subLabel = speaking ? 'SPEAKING' : thinking ? 'THINKING' : awake ? 'AWAKE' : quiet ? 'DND' : 'WAKE';
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">
  <rect x="4" y="4" width="136" height="136" rx="22" fill="${bg}" stroke="${awake ? accent : quiet ? '#111827' : '#1e3a5f'}" stroke-width="${awake ? 3.5 : 2}"/>
  <text x="72" y="23" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="13" font-weight="700" fill="${accent}">${esc(unit)}</text>
  <circle cx="72" cy="64" r="31" fill="none" stroke="${quiet ? '#0f172a' : '#1e293b'}" stroke-width="2.5"/>
  ${arc}
  <circle cx="72" cy="64" r="${pulseR}" fill="${accent}" fill-opacity="${awake ? '0.28' : quiet ? '0.08' : '0.16'}" stroke="${accent}" stroke-width="2"/>
  <circle cx="72" cy="64" r="7" fill="${accent}"/>
  <text x="72" y="124" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="16" font-weight="800" fill="${quiet ? '#64748b' : '#f8fafc'}">${subLabel}</text>
</svg>`;
}

function renderMicTile(state, frame, col) {
  const on = Boolean(state.host_duplex_running);
  const aec = Boolean(state.host_duplex_aec);
  const vad = String(state.vad_state || 'off');
  const speaking = Boolean(state.speaking);
  const rms = Math.min(1, Number(state.mic_rms || 0) * 14);
  const accent = speaking ? '#10b981' : vad === 'speech' ? '#f59e0b' : on ? '#06b6d4' : '#475569';
  const bars = [0, 1, 2, 3, 4].map((i) => {
    let h = 10;
    if (on) {
      const wave = 0.5 + 0.5 * Math.sin(frame * 0.65 + i * 0.95 + col * 0.5);
      const energy = speaking ? (0.55 + 0.45 * wave) : vad === 'speech' ? Math.max(0.4, rms * 0.8 + 0.35 * wave) : (0.18 + 0.22 * wave);
      h = Math.round(10 + energy * 46);
    }
    const x = 28 + i * 19;
    const y = Math.round(70 - h / 2);
    return `<rect x="${x}" y="${y}" width="11" height="${h}" rx="5" fill="${accent}"/>`;
  }).join('');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">
  <rect x="4" y="4" width="136" height="136" rx="22" fill="${on ? '#081822' : '#0b0e14'}" stroke="${on ? accent : '#232a36'}" stroke-width="${on ? 3.5 : 2}"/>
  <text x="72" y="24" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="13" font-weight="700" fill="${accent}">${on ? (aec ? 'MIC · AEC' : 'MIC LIVE') : 'MIC OFF'}</text>
  ${bars}
  <text x="72" y="124" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="15" font-weight="800" fill="#f8fafc">${speaking ? 'OUT' : vad === 'speech' ? 'HEARING' : on ? 'LISTENING' : 'MUTED'}</text>
</svg>`;
}

function renderCameraTile(state, frame, isVision) {
  const on = isVision ? Boolean(state.live_vision_running) : Boolean(state.camera_awake);
  const accent = isVision ? '#a855f7' : '#22c55e';
  const sweepY = 38 + ((frame * 5) % 52);
  const blink = (frame % 8) < 4;
  const objCount = Number(state.objects_count || 0);
  const faceCount = Number(state.faces_count || 0);
  const sub = on
    ? (isVision ? `${objCount} OBJ · SCAN` : (state.tracking ? `${faceCount} FACE · TRK` : `${objCount} OBJ · LIVE`))
    : (isVision ? 'OFF' : 'PARKED');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">
  <rect x="4" y="4" width="136" height="136" rx="22" fill="${on ? (isVision ? '#170d24' : '#0a1c12') : '#0b0e14'}" stroke="${on ? accent : '#232a36'}" stroke-width="${on ? 3.5 : 2}"/>
  <circle cx="24" cy="22" r="5" fill="${on ? (blink ? '#ef4444' : accent) : '#475569'}"/>
  <text x="122" y="26" text-anchor="end" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="13" font-weight="700" fill="${on ? accent : '#64748b'}">${isVision ? 'GEMMA' : 'LINK 2'}</text>
  <rect x="26" y="36" width="92" height="56" rx="10" fill="none" stroke="${on ? accent : '#334155'}" stroke-width="2" stroke-dasharray="14 6"/>
  ${on ? `<line x1="30" y1="${sweepY}" x2="114" y2="${sweepY}" stroke="${accent}" stroke-width="2.5" stroke-opacity="0.85"/>` : ''}
  <text x="72" y="70" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="18" font-weight="800" fill="#f8fafc">${isVision ? 'VISION' : 'CAM'}</text>
  <text x="72" y="122" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="13.5" font-weight="700" fill="${on ? '#e2e8f0' : '#94a3b8'}">${esc(sub)}</text>
</svg>`;
}

function renderSysMonTile(state) {
  const r = state.resources || {};
  const ramPct = Math.max(0, Math.min(100, Number(r.ram_pct || 0)));
  const gpuPct = Math.round(Number(r.gpu_pct || 0));
  const pressure = String(r.pressure_level || 'nominal').toUpperCase();
  const accent = pressure === 'CRITICAL' ? '#ef4444' : pressure === 'HIGH' ? '#f59e0b' : '#10b981';
  const circ = 2 * Math.PI * 24;
  const dash = ((ramPct / 100) * circ).toFixed(1);
  const pts = gpuHistory.map((v, i) => `${20 + i * 15},${126 - Math.round((v / 100) * 22)}`).join(' ');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">
  <rect x="4" y="4" width="136" height="136" rx="22" fill="#0b1118" stroke="${accent}" stroke-width="2.5"/>
  <text x="20" y="24" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="12" font-weight="700" fill="#94a3b8">RAM</text>
  <text x="124" y="24" text-anchor="end" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="12" font-weight="700" fill="#a855f7">GPU ${gpuPct}%</text>
  <circle cx="72" cy="62" r="24" fill="none" stroke="#1e293b" stroke-width="6"/>
  <circle cx="72" cy="62" r="24" fill="none" stroke="${accent}" stroke-width="6" stroke-dasharray="${dash} ${circ.toFixed(1)}" stroke-linecap="round" transform="rotate(-90 72 62)"/>
  <text x="72" y="67" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="15" font-weight="800" fill="#f8fafc">${esc(r.ram_used_gb ?? '?')}G</text>
  <polyline points="${pts}" fill="none" stroke="#a855f7" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
  <text x="72" y="136" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="11" font-weight="700" fill="${accent}">${esc(pressure)}</text>
</svg>`;
}

function renderSimpleTile({ top, main, sub, accent, active, flash = false }) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">
  <rect x="4" y="4" width="136" height="136" rx="22" fill="${active ? '#101b24' : '#0b0e14'}" stroke="${flash ? '#ef4444' : active ? accent : '#232a36'}" stroke-width="${flash ? 5 : active ? 3.5 : 2}"/>
  <circle cx="24" cy="24" r="6" fill="${active ? accent : '#475569'}"/>
  <text x="124" y="29" text-anchor="end" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="14" font-weight="700" fill="${active ? accent : '#64748b'}">${esc(top)}</text>
  <text x="72" y="80" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="24" font-weight="800" fill="#f8fafc">${esc(main)}</text>
  <text x="72" y="114" text-anchor="middle" font-family="-apple-system,Helvetica,Arial,sans-serif" font-size="15" font-weight="600" fill="${active ? '#e2e8f0' : '#94a3b8'}">${esc(sub)}</text>
</svg>`;
}

function renderBlackTile() {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144"><rect x="0" y="0" width="144" height="144" fill="#000000"/></svg>`;
}

function renderTransparentTile() {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144"/>`;
}

function tileFor(uuid, state, frame, col) {
  if (!state) {
    if (uuid === 'com.jaegerai.control.wake-ritual') {
      return renderSimpleTile({ top: 'JAEGER', main: 'OFFLINE', sub: 'No Bridge', accent: '#ef4444', active: false });
    }
    return renderBlackTile();
  }
  const awake = Boolean(state.droid_awake);
  const estop = Boolean(state.estop_latched);
  // Idle / standby page:
  //   - Online + idle (daytime / wallpaper visible): transparent tiles reveal the Stream Deck wallpaper behind the single center WAKE iris.
  //   - Do Not Disturb / quiet sleep hours (or wallpaper off): solid #000000 blackout across all 14 surrounding keys.
  if (!awake) {
    if (uuid === 'com.jaegerai.control.wake-ritual') {
      return renderWakeTile(state, frame, col);
    }
    if (uuid === 'com.jaegerai.control.estop' && estop) {
      return renderSimpleTile({
        top: 'SAFETY',
        main: 'E-STOP',
        sub: 'LATCHED',
        accent: '#ef4444',
        active: true,
        flash: (frame % 4) < 2,
      });
    }
    return state.deck_wallpaper_visible ? renderTransparentTile() : renderBlackTile();
  }
  if (state.stream_deck_enabled === false && uuid !== 'com.jaegerai.control.estop' && uuid !== 'com.jaegerai.control.sysmon' && uuid !== 'com.jaegerai.control.wake-ritual') {
    return renderSimpleTile({ top: 'DECK', main: 'LOCKED', sub: 'Enable in App', accent: '#64748b', active: false });
  }
  switch (uuid) {
    case 'com.jaegerai.control.mode-cycle': {
      const preset = String(state.preset || 'assistant').toUpperCase();
      const accent = preset === 'DROID' ? '#10b981' : preset === 'VOICE' ? '#06b6d4' : preset === 'PRIVACY' ? '#f59e0b' : '#6366f1';
      return renderSimpleTile({
        top: 'MODE',
        main: preset === 'ASSISTANT' ? 'ASSIST' : preset,
        sub: 'Tap to Switch',
        accent,
        active: preset !== 'PRIVACY',
      });
    }
    case 'com.jaegerai.control.headlights': {
      const hl = state.headlights || {};
      const ready = Boolean(hl.ready || hl.shortcuts_installed);
      const hasBackend = Boolean(hl.shortcuts_installed || hl.homeclaw_available);
      const enabled = Boolean(hl.enabled);
      const lit = Boolean(hl.lit);
      const sub = !hasBackend ? 'SETUP' : !ready ? 'OFFLINE' : !enabled ? 'OPT-IN' : lit ? 'LIVE ON' : 'OFF';
      return renderSimpleTile({
        top: 'LAMP',
        main: 'LIGHTS',
        sub,
        accent: lit ? '#fbbf24' : !ready && hasBackend ? '#ef4444' : enabled ? '#38bdf8' : '#64748b',
        active: lit,
      });
    }
    case 'com.jaegerai.control.wake-ritual':
      return renderWakeTile(state, frame, col);
    case 'com.jaegerai.control.duplex':
      return renderMicTile(state, frame, col);
    case 'com.jaegerai.control.camera':
      return renderCameraTile(state, frame, false);
    case 'com.jaegerai.control.live-vision':
      return renderCameraTile(state, frame, true);
    case 'com.jaegerai.control.sysmon':
      return renderSysMonTile(state);
    case 'com.jaegerai.control.sleep-mode':
      return renderSimpleTile({
        top: 'PARK',
        main: state.droid_awake ? 'SLEEP' : 'PARKED',
        sub: state.camera_sleeping ? 'Lens -85°' : 'Standby All',
        accent: '#f59e0b',
        active: !state.droid_awake,
      });
    case 'com.jaegerai.control.webui':
      return renderSimpleTile({
        top: 'INPUT',
        main: 'WEB UI',
        sub: state.webui_live ? `LIVE (${state.webui_clients ?? 0})` : 'OFF',
        accent: '#3b82f6',
        active: Boolean(state.webui_live),
      });
    case 'com.jaegerai.control.watch':
      return renderSimpleTile({
        top: 'AUDIO',
        main: 'WATCH',
        sub: state.watch_live?.running ? `${state.watch_live.segments_ingested ?? 0} seg` : 'OFF',
        accent: '#ec4899',
        active: Boolean(state.watch_live?.running),
      });
    case 'com.jaegerai.control.track':
      return renderSimpleTile({
        top: 'GIMBAL',
        main: 'TRACK',
        sub: state.tracking ? 'LOCKED' : 'OFF',
        accent: '#14b8a6',
        active: Boolean(state.tracking),
      });
    case 'com.jaegerai.control.interrupt':
      return renderSimpleTile({
        top: 'BARGE-IN',
        main: 'STOP',
        sub: state.speaking ? 'CUT SPEECH' : 'Interrupt',
        accent: '#f97316',
        active: Boolean(state.speaking || state.resources?.thinking),
      });
    case 'com.jaegerai.control.look-now':
      return renderSimpleTile({
        top: 'CAMERA',
        main: 'LOOK',
        sub: state.camera_awake ? 'Inspect' : 'Wake Cam',
        accent: '#38bdf8',
        active: Boolean(state.camera_awake),
      });
    case 'com.jaegerai.control.daily-brief':
      return renderSimpleTile({
        top: 'ASSIST',
        main: 'BRIEF',
        sub: 'Schedule',
        accent: '#818cf8',
        active: false,
      });
    case 'com.jaegerai.control.estop':
      return renderSimpleTile({
        top: 'SAFETY',
        main: 'E-STOP',
        sub: state.estop_latched ? 'LATCHED' : 'SAFE',
        accent: state.estop_latched ? '#ef4444' : '#64748b',
        active: Boolean(state.estop_latched),
        flash: Boolean(state.estop_latched) && (frame % 4) < 2,
      });
    default:
      return renderSimpleTile({
        top: 'JAEGER',
        main: 'READY',
        sub: 'Live',
        accent: '#38bdf8',
        active: true,
      });
  }
}

const args = parseArgs(process.argv.slice(2));
if (!args.port || !args.pluginUUID || !args.registerEvent) {
  console.error('[jaeger-deck-plugin] Missing Stream Deck CLI arguments (-port, -pluginUUID, -registerEvent).');
  process.exit(1);
}

const visibleContexts = new Map(); // context -> { uuid, row, col }
const ws = createLoopbackWebSocket(args.port);

function send(msg) {
  if (ws.readyState === 1) ws.send(JSON.stringify(msg));
}

function renderVisibleKeys() {
  if (!visibleContexts.size) return;
  tick += 1;
  for (const [context, meta] of visibleContexts.entries()) {
    const svg = tileFor(meta.uuid, latestState, tick, meta.col);
    if (svg !== null && lastFrameByContext.get(context) !== svg) {
      lastFrameByContext.set(context, svg);
      send({ event: 'setTitle', context, payload: { title: '', target: 0 } });
      send({ event: 'setImage', context, payload: { image: toDataUri(svg), target: 0 } });
    }
  }
}

let stateTimer = null;
let animTimer = null;

function scheduleLoops() {
  if (stateTimer) clearInterval(stateTimer);
  if (animTimer) clearInterval(animTimer);
  // Poll live state rapidly (450 ms) when awake, gently (2000 ms) in standby
  stateTimer = setInterval(() => {
    if (!visibleContexts.size) return;
    if (latestState?.droid_awake || tick % 4 === 0) {
      void pollDeckState();
    }
  }, 450);
  // Render smooth ~8 fps SVG animation frames when awake/estop, gentle 1 fps in standby
  animTimer = setInterval(() => {
    if (!visibleContexts.size) return;
    const fast = Boolean(latestState?.droid_awake || latestState?.estop_latched || latestState?.resources?.thinking);
    if (fast || tick % 8 === 0) {
      renderVisibleKeys();
    } else {
      tick += 1;
    }
  }, 125);
}

ws.addEventListener('open', () => {
  send({ event: args.registerEvent, uuid: args.pluginUUID });
  void pollDeckState().then(renderVisibleKeys);
  scheduleLoops();
});

ws.addEventListener('message', async (ev) => {
  let msg;
  try {
    msg = JSON.parse(String(ev.data));
  } catch {
    return;
  }
  const { event, action, context, payload } = msg;
  if (event === 'willAppear' && context && action) {
    const coords = payload?.coordinates || {};
    visibleContexts.set(context, { uuid: action, row: Number(coords.row || 0), col: Number(coords.column || 0) });
    void pollDeckState().then(renderVisibleKeys);
  } else if (event === 'willDisappear' && context) {
    visibleContexts.delete(context);
    lastFrameByContext.delete(context);
  } else if (event === 'keyDown' && context && action) {
    const awake = Boolean(latestState?.droid_awake);
    const estop = Boolean(latestState?.estop_latched);
    if (!awake && action !== 'com.jaegerai.control.wake-ritual' && !(action === 'com.jaegerai.control.estop' && estop)) {
      return;
    }
    const deckAct = ACTION_MAP[action];
    if (!deckAct) return;
    try {
      const res = await postDeckAction(deckAct);
      send({ event: res?.ok === false ? 'showAlert' : 'showOk', context });
    } catch {
      send({ event: 'showAlert', context });
    }
    void pollDeckState().then(renderVisibleKeys);
  }
});
