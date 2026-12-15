// Pure-browser mock backend for Jaeger Nexus v1.0.5 + Liquid Glass UIs
// Intercepts fetch / EventSource / WebSocket so Chat, Pill-Bot, 3D Isometric Live Office,
// iStat System Monitor, Work & Queue, Droid, and Logs run 100% standalone.
(function () {
  const nowSec = Date.now() / 1000;
  const nowIso = new Date().toISOString();

  const faces = [
    { id: 'pillbot', name: 'Jaeger Pill-Bot', kind: 'flat', category: 'core', style: { accent: '#38bdf8' } },
    { id: 'jp01', name: 'JP-01 Visor', kind: 'flat', category: 'core', style: { accent: '#6366f1' } },
  ];

  const sysmonHistory = Array.from({ length: 30 }, (_, i) => ({
    t: nowSec - (30 - i) * 2,
    cpu: 18 + Math.sin(i * 0.4) * 7,
    gpu: 24 + Math.cos(i * 0.3) * 9,
    ram: 52 + Math.sin(i * 0.2) * 3,
    swap: 4,
  }));

  const sysmon = {
    ok: true,
    current: {
      timestamp: nowSec,
      platform: 'Apple Silicon (32 GB Unified)',
      cpu_cores: 12,
      cpu_pct: 21.4,
      load_avg: [1.82, 1.65, 1.44],
      gpu_utilization_pct: 28.0,
      gpu_renderer_pct: 22.0,
      gpu_tiler_pct: 6.0,
      gpu_in_use_gb: 16.8,
      gpu_alloc_gb: 21.5,
      ram_total_gb: 32.0,
      ram_used_gb: 17.4,
      ram_available_gb: 14.6,
      ram_used_pct: 54.4,
      ram_wired_gb: 3.1,
      ram_compressed_gb: 1.2,
      swap_total_gb: 4.0,
      swap_used_gb: 0.2,
      thermal_state: 'nominal',
      pressure_level: 'nominal',
      pressure_reasons: [],
      vrm_recommended_fps: 60,
      top_processes: [
        { pid: 4102, name: 'omlx-server (Qwen4-35B)', cpu_pct: 12.4, rss_mb: 16800 },
        { pid: 4120, name: 'jaeger-gateway', cpu_pct: 3.1, rss_mb: 245 },
        { pid: 4188, name: 'jaeger-droid-vision', cpu_pct: 4.2, rss_mb: 410 },
      ],
    },
    history: sysmonHistory,
    guard_actions: [
      { timestamp: nowSec - 90, level: 'info', action: 'residency_lock', detail: '1 heavy local model resident (Qwen4-35B-A3B-oQ3e-mtp)' },
    ],
    agent_activity: {
      thinking: false,
      active_runs: 1,
      status_label: 'Live Office active (Cleanroom Mock)',
      active_model: 'omlx/Qwen4-35B-A3B-oQ3e-mtp',
      idle_life_enabled: true,
      estop_active: false,
    },
  };

  const officeState = {
    ok: true,
    updated_at: nowIso,
    room: 'ai_hq',
    theme: 'observatory',
    agents: [
      { id: 'jaeger', name: 'Jaeger (Dispatcher)', role: 'dispatcher', state: 'working', activity: 'Coordinating cleanroom UI audit', desk: 'command', color: '#38bdf8', progress: 0.82 },
      { id: 'coder', name: 'Coder', role: 'coder', state: 'coding', activity: 'Refactoring NexusUI telemetry widgets', desk: 'engineering', color: '#6366f1', progress: 0.65 },
      { id: 'researcher', name: 'Researcher', role: 'researcher', state: 'reading', activity: 'Auditing Hermes Portal token contrast', desk: 'research', color: '#a855f7', progress: 0.91 },
      { id: 'ops', name: 'Ops', role: 'ops', state: 'monitoring', activity: 'Watching 32 GB RAM + Droid gimbal', desk: 'ops', color: '#10b981', progress: 1.0 },
      { id: 'creator', name: 'Creator', role: 'creator', state: 'idle', activity: 'Ready for media & storyboards', desk: 'studio', color: '#f59e0b', progress: 0.4 },
    ],
    tasks: [
      { id: 't1', title: 'Isolate all historical UI systems', status: 'in_progress', owner: 'coder', priority: 'high' },
      { id: 't2', title: 'Verify 0 console errors across cleanroom gallery', status: 'running', owner: 'ops', priority: 'high' },
    ],
    events: [
      { ts: nowIso, agent: 'jaeger', message: 'Cleanroom isolation pipeline active' },
      { ts: nowIso, agent: 'coder', message: 'Loaded 29 original NexusUI hardware widgets' },
    ],
  };

  const sessions = [
    {
      id: 'sess-cleanroom-1',
      session_id: 'sess-cleanroom-1',
      title: 'Cleanroom UI Isolation & Audit',
      updated_at: nowIso,
      created_at: nowIso,
      message_count: 2,
      messages: [
        { id: 1, role: 'user', content: 'Show me the unified Liquid Glass / Nexus UI running cleanly without a live Gateway.', timestamp: nowIso },
        { id: 2, role: 'assistant', content: 'Running in **100% standalone cleanroom mode**.\n\n- **Chat + Living Avatar:** Active beside the transcript\n- **Live Office:** 5 specialist agents active at their desks\n- **iStat System Monitor:** Tracking 32 GB Apple Silicon budget (`17.4 / 32 GB` nominal)\n- **Droid OS:** Gimbal parked, E-Stop disarmed, camera standby.', timestamp: nowIso },
      ],
    },
  ];

  const models = [
    { id: 'omlx/Qwen4-35B-A3B-oQ3e-mtp', name: 'Qwen4-35B-A3B (oMLX Local)', provider: 'oMLX Local', local: true },
    { id: 'ollama/qwen3.5:9b', name: 'Qwen 3.5 9B (Ollama Local)', provider: 'Ollama Local', local: true },
    { id: 'anthropic/claude-sonnet-4-6', name: 'Claude Sonnet 4.6', provider: 'Anthropic', local: false },
    { id: 'openai/gpt-5.4', name: 'GPT-5.4 (Codex)', provider: 'OpenAI', local: false },
    { id: 'google/gemini-3.1-pro', name: 'Gemini 3.1 Pro', provider: 'Google', local: false },
  ];

  function jsonRes(data, status = 200) {
    return new Response(JSON.stringify(data), {
      status,
      headers: { 'content-type': 'application/json' },
    });
  }

  class MockEventSource {
    constructor(url) {
      this.url = url;
      this.readyState = 1;
      this.listeners = {};
      setTimeout(() => {
        if (typeof this.onopen === 'function') this.onopen(new Event('open'));
        const emit = (type, payload) => {
          const ev = new MessageEvent(type, { data: JSON.stringify(payload) });
          (this.listeners[type] || []).forEach((fn) => fn(ev));
          if (type === 'message' && typeof this.onmessage === 'function') this.onmessage(ev);
        };
        if (String(url).includes('/events')) {
          emit('message', { type: 'history', messages: sessions[0].messages, session: sessions[0].id });
          emit('message', { type: 'status', ready: true, brain: 'omlx/Qwen4-35B-A3B-oQ3e-mtp', mood: 'calm' });
        }
      }, 40);
    }
    addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
    removeEventListener(t, fn) { this.listeners[t] = (this.listeners[t] || []).filter((f) => f !== fn); }
    close() { this.readyState = 2; }
  }
  window.EventSource = MockEventSource;

  const RealWS = window.WebSocket;
  window.WebSocket = function (url, protocols) {
    const s = String(url);
    if (s.includes('/v1/') || s.includes('/ws') || s.includes('33418') || s.includes('8790') || s.includes('8798') || s.includes('417')) {
      const fake = {
        readyState: 1,
        send() {},
        close() { this.readyState = 3; },
        addEventListener() {},
        removeEventListener() {},
      };
      setTimeout(() => { if (typeof fake.onopen === 'function') fake.onopen(new Event('open')); }, 25);
      return fake;
    }
    return new RealWS(url, protocols);
  };

  const realFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    const rawUrl = typeof input === 'string' ? input : (input instanceof URL ? input.href : input.url);
    const u = new URL(rawUrl, location.href);
    const path = u.pathname;
    const isExternalAsset = /\.(js|css|svg|png|jpg|jpeg|webp|woff2?|ttf|vrm|glb|json|wasm)$/i.test(path) && !path.startsWith('/api/') && !path.startsWith('/v1/');
    if (isExternalAsset) return realFetch(input, init);
    if (u.origin === location.origin && (path === '/' || path === '/index.html' || path.startsWith('/assets/'))) {
      return realFetch(input, init);
    }

    let body = {};
    if (init && typeof init.body === 'string') {
      try { body = JSON.parse(init.body); } catch (_) {}
    }

    if (path === '/config' || path === '/api/config' || path.endsWith('/ui/config')) {
      return jsonRes({
        name: 'Jaeger',
        title: 'Jaeger AI (Cleanroom Mock)',
        company: 'Jenkins Robotics',
        suggestions: ['Audit Droid gimbal latency', 'Inspect Live Office agents', 'Check 32 GB Apple Silicon memory'],
        gateway: 'http://127.0.0.1:33418 (Mock)',
        webui: location.origin,
        faces,
        worn: 'pillbot',
      });
    }
    if (path === '/health' || path === '/api/health' || path === '/v1/health') {
      return jsonRes({ ok: true, ready: true, status: 'healthy', brain: 'omlx/Qwen4-35B-A3B-oQ3e-mtp', voice: 'kokoro-24k', hearing: 'whisper-local', session: sessions[0].id });
    }
    if (path === '/shell/status' || path === '/api/shell/status') {
      return jsonRes({
        gateway: 'http://127.0.0.1:33418',
        gateway_up: true,
        webui: location.origin,
        shell: 'Cleanroom Mock',
        paused: false,
        hotkey: '⌥Space',
        history_app_names: false,
        login: false,
        droid: ['camera:standby', 'gimbal:parked', 'voice:ready'],
        droid_raw: { awake: true, sleeping: false, estop_latched: false, pan_deg: 0, tilt_deg: 4 },
        tasks: { state: 'ok', running: [{ request_id: 'r1', title: 'Cleanroom UI verification', step: 'Running mock sensors', status: 'running', elapsed_s: 12 }], recent: [] },
        permissions: { shell: 'ask', files: 'allow', hardware: 'estop-gated' },
        sysmon,
      });
    }
    if (path.includes('sysmon') || path.includes('/system/monitor')) {
      return jsonRes(sysmon);
    }
    if (path.includes('/office') || path.includes('/live-office')) {
      return jsonRes(officeState);
    }
    if (path.includes('/droid')) {
      return jsonRes({ ok: true, awake: true, sleeping: false, camera: 'standby', estop_latched: false, estop_active: false, pose: { pan_deg: 0, tilt_deg: 4, zoom: 1, tracking: true, scanning: false } });
    }
    if (path.includes('/permissions')) {
      return jsonRes({ ok: true, autonomy_mode: 'smart', modes: [{ id: 'smart', label: 'Smart', description: 'Approve external side effects only' }, { id: 'auto', label: 'Auto', description: 'Autonomous execution' }, { id: 'manual', label: 'Manual', description: 'Approve all tool actions' }] });
    }
    if (path.includes('/models')) {
      return jsonRes({ ok: true, active: models[0].id, jev_active: true, models: models.map(m => ({ ...m, is_cloud: !m.local })), routing: { reasoning_effort: 'medium', routing_mode: 'auto', primary: models[0].id, fallback: models[2].id }, default: models[0].id, current: models[0].id });
    }
    if (path.endsWith('/queue') || path.includes('/queue?')) {
      return jsonRes({ ok: true, active: null, queue: [], paused: false });
    }
    if (path.includes('/sessions') || path.includes('/history')) {
      return jsonRes({ ok: true, sessions, messages: sessions[0].messages, total: sessions.length, queue: [], active: null, checkpoints: [] });
    }
    if (path.includes('/characters') || path.includes('/avatars') || path.includes('/faces')) {
      return jsonRes({ ok: true, characters: faces, faces, avatars: faces, worn: 'pillbot' });
    }
    if (path.includes('/work') || path.includes('/tasks') || path.includes('/goals')) {
      return jsonRes({ ok: true, tasks: officeState.tasks, goals: [{ id: 'g1', title: 'Ship unified modular Jaeger UI', status: 'active', progress: 0.7 }], grants: [], running: [], recent: [] });
    }
    if (path.includes('/logs')) {
      return jsonRes({ ok: true, logs: [{ ts: nowIso, level: 'info', source: 'cleanroom', message: 'Pure-browser mock active — zero Gateway required' }], lines: ['[INFO] Cleanroom mock online'] });
    }
    if (path === '/say' || path.includes('/chat')) {
      const msg = String(body.text || body.message || body.prompt || '');
      if (msg) {
        sessions[0].messages.push({ id: Date.now(), role: 'user', content: msg, timestamp: new Date().toISOString() });
        sessions[0].messages.push({ id: Date.now() + 1, role: 'assistant', content: 'Cleanroom mock reply to: **' + msg + '**', timestamp: new Date().toISOString() });
      }
      return jsonRes({ ok: true, reply: 'Cleanroom mock reply to: ' + msg, session_id: sessions[0].id, request_id: 'req-' + Date.now() });
    }
    if (path.includes('/pending') || path.includes('/approvals')) {
      return jsonRes({ ok: true, destination: null, pending: [], approvals: [] });
    }
    if (false) {
      return jsonRes({ ok: true, pending: [], approvals: [] });
    }
    if (path.includes('/mind') || path.includes('/autonomy') || path.includes('/identity') || path.includes('/onboarding')) {
      return jsonRes({ ok: true, awakened: true, onboarded: true, completed: true, name: 'Jaeger', mood: 'calm', energy: 0.92, state: 'awake', autonomy_score: 0.88 });
    }
    return jsonRes({ ok: true, items: [], data: [], queue: [], active: null, running: [], recent: [], pending: [], approvals: [], messages: [], status: 'ok' });
  };
})();
