// The Swift shell's native surfaces as screen tabs, so they work in the window and in a browser tab alike.
// Shell: StatusItemController (status lines, tasks, pause, stack, login, reload, browser), DroidMenuController,
// MacControlMenuController. Settings: hotkey, pause, launch at login, permissions, history consent, deep links, notify.
// The window's menu-bar item (native.py) calls the same actions by the same names.
import { useEffect, useState } from 'react';
import { systemMonitor, relievePressure } from './gateway/monitor.ts';
import { act, openLink, shellStatus, type ShellStatus, type SysMonPayload } from './gateway/agent.ts';

function useStatus() {
  const [s, setS] = useState<ShellStatus | null>();
  const reload = () => shellStatus().then(setS);
  useEffect(() => { void reload(); const t = setInterval(reload, 3000); return () => clearInterval(t); }, []);
  return [s, reload] as const;
}

function Sparkline({ values, max = 100, color }: { values: number[]; max?: number; color: string }) {
  if (!values.length) return <svg className="sys-spark" viewBox="0 0 120 28" aria-hidden="true" />;
  const hi = Math.max(max, ...values, 1);
  const pts = values.map((v, i) => {
    const x = values.length === 1 ? 120 : (i / (values.length - 1)) * 120;
    const y = 26 - Math.max(0, Math.min(1, v / hi)) * 23;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const area = `0,28 ${pts.join(' ')} 120,28`;
  return (
    <svg className="sys-spark" viewBox="0 0 120 28" preserveAspectRatio="none" aria-hidden="true">
      <polygon points={area} fill={color} fillOpacity="0.16" />
      <polyline points={pts.join(' ')} fill="none" stroke={color} strokeWidth="1.75" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

function SystemMonitorPanel({ fallback, gatewayUp }: { fallback?: SysMonPayload; gatewayUp: boolean }) {
  const [mon, setMon] = useState<SysMonPayload | null>(fallback ?? null);
  const [relieving, setRelieving] = useState(false);
  const [reliefMsg, setReliefMsg] = useState('');

  const refresh = () => {
    systemMonitor()
      .then((d: SysMonPayload | null) => { if (d?.current) setMon(d); })
      .catch(() => undefined);
  };

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 3000);
    return () => clearInterval(id);
  }, []);

  const data = mon?.current ? mon : fallback;
  const cur = data?.current;
  const hist = data?.history ?? [];
  const activity = data?.agent_activity;
  const guards = (data?.guard_actions ?? []).slice(-5).reverse();

  const onRelieve = async () => {
    setRelieving(true);
    setReliefMsg('');
    try {
      const j = await relievePressure();
      if (j?.monitor?.current) setMon(j.monitor);
      const acts = Array.isArray(j?.actions) ? j.actions.join(', ') : 'Memory relieved';
      setReliefMsg(acts);
    } catch (e) {
      setReliefMsg((e as Error).message || 'Relief failed');
    } finally {
      setRelieving(false);
      setTimeout(() => setReliefMsg(''), 6000);
    }
  };

  if (!cur) {
    return (
      <section className="sysmon">
        <h3>System Monitor (This Mac)</h3>
        <p className="dim">{gatewayUp ? 'Collecting live CPU, Apple Silicon GPU, RAM & Swap telemetry…' : 'Gateway offline — system monitor unavailable.'}</p>
      </section>
    );
  }

  const level = String(cur.pressure_level || 'nominal');
  const ramColor = level === 'critical' ? '#ef4444' : level === 'high' ? '#f59e0b' : '#10b981';
  const swapColor = cur.swap_used_gb >= 10 ? '#ef4444' : cur.swap_used_gb >= 4 ? '#f59e0b' : '#06b6d4';
  const swapMax = Math.max(8, cur.swap_total_gb || 0, ...hist.map(h => h.swap));

  return (
    <section className="sysmon">
      <div className="sysmon-head">
        <div>
          <h3>System Monitor · {cur.platform}</h3>
          <div className="sysmon-pills">
            <span className={`sys-pill ${activity?.thinking ? 'thinking' : 'idle'}`}>
              {activity?.thinking ? '● ' : '○ '}{activity?.status_label ?? 'Idle'}
            </span>
            <span className={`sys-pill pressure-${level}`}>
              Pressure: {level.toUpperCase()} · VRM {cur.vrm_recommended_fps === 0 ? 'PAUSED' : `${Math.min(30, cur.vrm_recommended_fps)} fps`}
            </span>
            {activity?.active_model ? <span className="sys-pill model">{activity.active_model}</span> : null}
          </div>
        </div>
        <div className="sysmon-cta">
          <button className="primary" disabled={!gatewayUp || relieving} onClick={onRelieve}>
            {relieving ? 'Freeing…' : 'Free Memory Now'}
          </button>
          {reliefMsg ? <small className="dim">{reliefMsg}</small> : null}
        </div>
      </div>

      {cur.pressure_reasons?.length ? (
        <div className={`sysmon-banner pressure-${level}`}>
          <strong>Pressure Guard Active:</strong> {cur.pressure_reasons.join(' · ')}
        </div>
      ) : null}

      <div className="sysmon-grid">
        <div className="sys-card">
          <div className="sys-card-top">
            <span>CPU</span>
            <strong>{cur.cpu_pct.toFixed(0)}%</strong>
          </div>
          <Sparkline values={hist.map(h => h.cpu)} max={100} color="#3b82f6" />
          <small className="dim">{cur.cpu_cores} cores · Load {cur.load_avg.map(n => n.toFixed(1)).join(' / ')}</small>
        </div>

        <div className="sys-card">
          <div className="sys-card-top">
            <span>Apple GPU</span>
            <strong>{cur.gpu_utilization_pct.toFixed(0)}%</strong>
          </div>
          <Sparkline values={hist.map(h => h.gpu)} max={100} color="#a855f7" />
          <small className="dim">Metal {cur.gpu_in_use_gb.toFixed(1)} GB · R {cur.gpu_renderer_pct.toFixed(0)}% · T {cur.gpu_tiler_pct.toFixed(0)}%</small>
        </div>

        <div className="sys-card">
          <div className="sys-card-top">
            <span>Unified RAM</span>
            <strong>{cur.ram_used_pct.toFixed(0)}%</strong>
          </div>
          <Sparkline values={hist.map(h => h.ram)} max={100} color={ramColor} />
          <small className="dim">{cur.ram_used_gb.toFixed(1)} / {cur.ram_total_gb.toFixed(0)} GB · {cur.ram_available_gb.toFixed(1)} GB free · {cur.ram_compressed_gb.toFixed(1)} GB comp</small>
        </div>

        <div className="sys-card">
          <div className="sys-card-top">
            <span>Swap &amp; Thermal</span>
            <strong>{cur.swap_used_gb.toFixed(1)} GB</strong>
          </div>
          <Sparkline values={hist.map(h => h.swap)} max={swapMax} color={swapColor} />
          <small className="dim">Thermal: {cur.thermal_state} · Swap cap {cur.swap_total_gb.toFixed(1)} GB</small>
        </div>
      </div>

      {cur.top_processes?.length ? (
        <div className="sys-procs">
          <h4>Top &amp; Watched Processes</h4>
          <table>
            <thead>
              <tr><th>Process</th><th>PID</th><th>CPU</th><th>RAM</th></tr>
            </thead>
            <tbody>
              {cur.top_processes.map(p => (
                <tr key={p.pid} className={/windowserver|webkit|jaeger|ollama/i.test(p.name) ? 'watched' : ''}>
                  <td>{p.name}</td>
                  <td><code>{p.pid}</code></td>
                  <td>{p.cpu_pct.toFixed(1)}%</td>
                  <td>{p.rss_mb >= 1024 ? `${(p.rss_mb / 1024).toFixed(2)} GB` : `${p.rss_mb.toFixed(0)} MB`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {guards.length ? (
        <div className="sys-guard-log">
          <h4>Pressure Guard Log</h4>
          <ul className="lines">
            {guards.map((g, idx) => (
              <li key={`${g.timestamp}-${idx}`}>
                <code>{new Date(g.timestamp * 1000).toLocaleTimeString()}</code> · <strong>{g.action}</strong> ({g.level}): {g.detail}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

function Button({ name, arg, label, confirm, disabled, after, onResult }: {
  name: string; arg?: unknown; label: string; confirm?: string; disabled?: boolean; after?: () => void; onResult?: (r: unknown) => void;
}) {
  const [busy, setBusy] = useState(false), [ask, setAsk] = useState(false), [msg, setMsg] = useState('');
  const go = async () => {
    setAsk(false); setBusy(true); setMsg('');
    try { const r = await act(name, arg); onResult?.(r); setMsg(typeof r === 'object' && r && 'ok' in r ? ((r as { ok: boolean }).ok ? 'Done' : 'Failed') : 'Done'); }
    catch (e) { setMsg((e as Error).message); }
    finally { setBusy(false); after?.(); setTimeout(() => setMsg(''), 4000); }
  };
  if (ask) return <span className="confirm">{confirm} <button className="ghost" onClick={go}>{label.replace('…', '')}</button><button className="ghost" onClick={() => setAsk(false)}>Cancel</button></span>;
  return <span className="act"><button className="ghost" disabled={disabled || busy} onClick={() => (confirm ? setAsk(true) : go())}>{busy ? '…' : label}</button>{msg ? <small className="dim"> {msg}</small> : null}</span>;
}

export function Shell({ webui, only }: { webui: string; only?: string }) {
  const [s, reload] = useStatus();
  const [mac, setMac] = useState<Record<string, string> | null>(null);
  if (s === undefined) return <div className="settings dim">Loading…</div>;
  if (!s) return <p role="status">Mac controls are unavailable here. Open the Jaeger AI Mac app to manage its window, login item and system permissions.</p>;
  const d = s.droid_raw ?? {}, up = s.gateway_up, estop = !!d.estop_latched, awake = !!d.awake;
  const t = s.tasks;
  const show = (k: string) => {
    if (!only) return true;
    if (only === 'monitor') return k === 'sysmon' || k === 'mac';
    if (only === 'stack') return k === 'status' || k === 'tasks' || k === 'stack';
    if (only === 'status') return k === 'sysmon' || k === 'status' || k === 'stack';
    return only === k;
  };
  return (
    <div className="settings shell">
      {show('sysmon') ? <SystemMonitorPanel fallback={s.sysmon} gatewayUp={up} /> : null}
      {show('status') ? <section>
        <h3>Status</h3>
        <ul className="lines"><li>{s.webui}</li><li>{s.gateway}</li><li>{s.shell}</li></ul>
        <div className="acts">
          <Button name="shell.pause" label={s.paused ? 'Resume Jaeger Shell' : 'Pause Jaeger Shell'} after={reload} />
          <Button name="window.show" label="Show Jaeger" />
          <a className="ghost link" href={webui} target="_blank" rel="noreferrer">Open in Browser</a>
          <button className="ghost" onClick={() => location.reload()}>Reload</button>
        </div>
      </section> : null}
      {show('tasks') ? <section>
        <h3>Tasks</h3>
        {t.state === 'unsupported' ? <p className="dim">The Gateway has no /v1/live/tasks route, so live tasks and their notifications are off (the Swift app stops polling the same way).</p>
          : <ul className="lines">
            <li>{t.running.length ? `Tasks running (${t.running.length})` : 'Tasks: none running'}</li>
            {t.running.map(x => <li key={x.request_id}>⟳ {x.title} — {x.step} ({Math.round(x.elapsed_s ?? 0)} s)</li>)}
            {t.recent.map(x => <li key={x.request_id}>{x.status === 'failed' ? '✕' : '✓'} {x.title}</li>)}
          </ul>}
      </section> : null}
      {show('stack') ? <section>
        <h3>Jaeger stack</h3>
        <div className="acts">
          <Button name="stack.start" label="Start…" confirm="Start the Jaeger stack?" after={reload} />
          <Button name="stack.restart" label="Restart…" confirm="Restart the Jaeger stack?" after={reload} />
          <Button name="stack.stop" label="Stop…" confirm="Stop the Jaeger stack?" after={reload} />
        </div>
      </section> : null}
      {show('droid') ? <section>
        <h3>Droid</h3>
        <ul className="lines">{s.droid.map(l => <li key={l}>{l}</li>)}</ul>
        <div className="acts">
          {awake ? <Button name="droid.sleep" label="Turn Off Droid Mode (Sleep & Park)" disabled={!up} after={reload} />
            : <Button name="droid.wake" label="Turn On Droid Mode (Wake)" disabled={!up || estop} after={reload} />}
          <Button name="droid.park" label="Park Camera Now (Privacy)" disabled={!up} after={reload} />
          <Button name="droid.center" label="Center Camera" disabled={!up || !awake || estop} />
          <Button name="open.droid" label="Open Droid View" />
          <Button name="droid.refresh" label="Refresh Droid Peripherals" disabled={!up} after={reload} />
        </div>
      </section> : null}
      {show('mac') ? <section>
        <h3>Mac</h3>
        <div className="acts">
          <Button name="mac.lock" label="Lock Mac" confirm="Lock this Mac now?" />
          <Button name="mac.display_off" label="Turn Display Off" />
          <Button name="mac.status" label="Mac Status…" onResult={r => setMac(r as Record<string, string>)} />
        </div>
        {mac ? <dl className="kv"><dt>Uptime</dt><dd>{mac.uptime}</dd><dt>Disk free</dt><dd>{mac.disk_free}</dd><dt>Battery</dt><dd>{mac.battery}</dd></dl> : null}
      </section> : null}
    </div>
  );
}

const HOTKEYS = { 'ctrl-opt-j': '⌃⌥J', 'ctrl-opt-k': '⌃⌥K', 'ctrl-opt-space': '⌃⌥Space (same as the Swift app)', 'opt-space': '⌥Space' };

export function Settings() {
  const [s, reload] = useStatus();
  const [link, setLink] = useState(''), [linkMsg, setLinkMsg] = useState('');
  if (s === undefined) return <div className="settings dim">Loading…</div>;
  if (!s) return <p role="status">Mac controls are unavailable here. Open the Jaeger AI Mac app to manage its window, login item and system permissions.</p>;
  return (
    <div className="settings">
      <section>
        <h3>Window</h3>
        <label>Global hotkey (shows and hides the window; needs Accessibility for other apps' keys)
          <select value={s.hotkey} onChange={e => act('hotkey.set', e.target.value).then(reload)}>
            {Object.entries(HOTKEYS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label className="row"><input type="checkbox" checked={!!s.show_dock_icon} onChange={() => act('dock.toggle', !s.show_dock_icon).then(reload)} />Show icon in Dock (off = Menu Bar only)</label>
        <label className="row"><input type="checkbox" checked={s.paused} onChange={() => act('shell.pause').then(reload)} />Pause the shell (hotkey off)</label>
        <label className="row"><input type="checkbox" checked={s.login} onChange={() => act('login.toggle').then(reload)} />Launch Jaeger AI at login (single unified Login Item)</label>
        {s.supervisor?.tailnet_configured ? (
          <label className="row"><input type="checkbox" checked={!!s.tailnet_enabled} onChange={() => act('tailnet.toggle', !s.tailnet_enabled).then(reload)} />Enable Tailscale phone access ({s.supervisor.tailnet_running ? 'live' : 'stopped'})</label>
        ) : null}
        <label className="row"><input type="checkbox" checked={!!s.headless} onChange={() => act('headless.toggle', !s.headless).then(reload)} />Headless mode (WebUI only — hide Mac app window &amp; menu bar icon on next start)</label>
        <label className="row"><input type="checkbox" onChange={e => act('window.pin', e.target.checked)} />Keep the window on top</label>
        <p className="dim">
          Single-App Supervisor: closing this window hides Jaeger to the Menu Bar. Clicking <b>Quit Jaeger AI</b> shuts down Gateway, Kokoro voice, and Tailscale proxy together.
        </p>
      </section>
      <section>
        <h3>Permissions</h3>
        <ul className="list">{Object.entries(s.permissions).map(([k, v]) => <li key={k}><b>{k.replace('_', ' ')}</b><code>{v}</code><button className="ghost" onClick={() => act('settings.open', k)}>Open Settings</button></li>)}
        </ul>
        <label className="row"><input type="checkbox" checked={s.history_app_names} onChange={e => act('history.consent', e.target.checked).then(reload)} />Allow Jaeger to record foreground app names</label>
      </section>
      <section>
        <h3>Notifications and links</h3>
        <div className="acts"><Button name="notify.test" label="Send a test notification" /></div>
        <label>Open a jaeger:// link (jaeger://conversation/&lt;id&gt; or jaeger://notifications)
          <input value={link} placeholder="jaeger://notifications" onChange={e => setLink(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') openLink(link).then(r => setLinkMsg(`Opens ${JSON.stringify(r.destination)}`), err => setLinkMsg(err.message)); }} />
        </label>
        {linkMsg ? <p className="dim">{linkMsg}</p> : null}
      </section>
    </div>
  );
}
