import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Eye, EyeOff, Globe, RefreshCw, AlertTriangle, MapPin, ShieldAlert } from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import type { WorldviewEvent, WorldviewStateSnapshot } from '../gateway/worldview.ts';
import { detectWebGLSupport, type GlobeRenderer } from './renderer.ts';
import './worldview.css';

export type WorldviewPaneProps = {
  gateway: Gateway;
  sessionId: string | null;
};

function makeClientId(): string {
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  return c?.randomUUID ? `wv-${c.randomUUID().slice(0, 12)}` : `wv-${Date.now().toString(36)}`;
}

function freshnessLabel(ev: WorldviewEvent): string {
  if (ev.freshness_status === 'stale') return 'Stale fixture';
  if (ev.freshness_status === 'unknown') return 'Timestamp unknown';
  if (ev.is_fixture) return 'Fixture (not live)';
  return ev.freshness_status;
}

export function WorldviewPane({ gateway, sessionId }: WorldviewPaneProps) {
  const activeSid = sessionId || 'sess_jaeger_chat';
  const clientIdRef = useRef<string>(makeClientId());
  const canvasHostRef = useRef<HTMLDivElement>(null);
  const rendererRef = useRef<GlobeRenderer | null>(null);

  const [state, setState] = useState<WorldviewStateSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusNote, setStatusNote] = useState<string>('');
  const [webglReady, setWebglReady] = useState<boolean>(() => detectWebGLSupport());
  const [reducedMotion, setReducedMotion] = useState<boolean>(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return false;
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });

  const api = gateway.worldview;

  const refreshState = useCallback(async () => {
    if (!api) {
      setError('Worldview client is unavailable on this Gateway.');
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const snap = await api.getState(activeSid);
      setState(snap);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load Worldview state.');
    } finally {
      setLoading(false);
    }
  }, [api, activeSid]);

  // Attach client presence on mount & detach on unmount (Gateway retains session state cleanly).
  useEffect(() => {
    if (!api) return;
    const cid = clientIdRef.current;
    let alive = true;
    void api.updatePresence(activeSid, cid, 'attach').catch(() => {});
    const beat = window.setInterval(() => {
      if (alive) void api.updatePresence(activeSid, cid, 'attach').catch(() => {});
    }, 45_000);
    return () => {
      alive = false;
      window.clearInterval(beat);
      void api.updatePresence(activeSid, cid, 'detach').catch(() => {});
    };
  }, [api, activeSid]);

  useEffect(() => {
    void refreshState();
  }, [refreshState]);

  // Track prefers-reduced-motion dynamically
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = () => {
      setReducedMotion(mq.matches);
      rendererRef.current?.setReducedMotion(mq.matches);
    };
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);

  const handleSelectEvent = useCallback(
    async (eventId: string) => {
      if (!api) return;
      setError(null);
      try {
        const res = await api.selectEvent(activeSid, eventId);
        setState(res.state);
        rendererRef.current?.focusEvent(eventId, { instant: reducedMotion });
        setStatusNote(`Selected ${eventId}`);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not select event.');
      }
    },
    [api, activeSid, reducedMotion],
  );

  const handleToggleLayer = useCallback(
    async (layerId: string, nextVisible: boolean) => {
      if (!api) return;
      setError(null);
      try {
        const res = await api.dispatchCommand(activeSid, 'worldview.setLayerVisibility', {
          layer_id: layerId,
          visible: nextVisible,
        });
        setState((prev) => (prev ? { ...prev, visible_layers: { ...prev.visible_layers, [layerId]: nextVisible } } : prev));
        rendererRef.current?.setLayerVisibility(layerId, nextVisible);
        await api.ackCommand(activeSid, res.receipt.command_id, true, null, `Layer ${layerId} set to ${nextVisible}`);
        setStatusNote(`${layerId} layer ${nextVisible ? 'shown' : 'hidden'}`);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not update layer visibility.');
      }
    },
    [api, activeSid],
  );

  const selectEventRef = useRef(handleSelectEvent);
  selectEventRef.current = handleSelectEvent;
  const stateRef = useRef(state);
  stateRef.current = state;
  const reducedMotionRef = useRef(reducedMotion);
  reducedMotionRef.current = reducedMotion;

  // Lazy-load ThreeGlobeRenderer only when mounted and WebGL is supported
  useEffect(() => {
    const host = canvasHostRef.current;
    if (!host || !webglReady) return;
    let cancelled = false;
    let instance: GlobeRenderer | null = null;

    void (async () => {
      try {
        const { ThreeGlobeRenderer } = await import('./ThreeGlobeRenderer.ts');
        if (cancelled) return;
        instance = new ThreeGlobeRenderer();
        instance.setReducedMotion(reducedMotionRef.current);
        await instance.mount(host, {
          onSelectEvent: (eid) => {
            void selectEventRef.current(eid);
          },
          onRenderError: () => {
            setWebglReady(false);
          },
        });
        if (cancelled) {
          instance.dispose();
          return;
        }
        rendererRef.current = instance;
        const current = stateRef.current;
        if (current) {
          instance.setReducedMotion(reducedMotionRef.current);
          instance.setEvents(current.events, current.visible_layers);
          instance.setSelected(current.selected_event_id);
          if (current.focus_target_event_id) {
            instance.focusEvent(current.focus_target_event_id, { instant: reducedMotionRef.current });
          }
        }
      } catch {
        setWebglReady(false);
      }
    })();

    const ro = new ResizeObserver(([entry]) => {
      if (!entry) return;
      rendererRef.current?.resize(entry.contentRect.width, entry.contentRect.height);
    });
    ro.observe(host);

    return () => {
      cancelled = true;
      ro.disconnect();
      if (rendererRef.current === instance) rendererRef.current = null;
      instance?.dispose();
    };
  }, [webglReady]); // eslint-disable-line react-hooks/exhaustive-deps

  // Push Gateway state into the mounted GlobeRenderer
  useEffect(() => {
    const r = rendererRef.current;
    if (!r || !state) return;
    r.setReducedMotion(reducedMotion);
    r.setEvents(state.events, state.visible_layers);
    r.setSelected(state.selected_event_id);
    if (state.focus_target_event_id) {
      r.focusEvent(state.focus_target_event_id, { instant: reducedMotion });
    }
  }, [state, reducedMotion]);

  // Listen to live Gateway WS events (`worldview.eventSelected`, `worldview.command`)
  useEffect(() => {
    return gateway.onEvent((ev) => {
      if (ev.type === 'worldview.eventSelected') {
        const eid = typeof ev.payload?.event_id === 'string' ? ev.payload.event_id : null;
        if (eid) {
          rendererRef.current?.focusEvent(eid, { instant: reducedMotion });
        }
        void refreshState();
      } else if (ev.type === 'worldview.command') {
        const p = ev.payload ?? {};
        const cmd = typeof p.command === 'string' ? p.command : '';
        const cmdId = typeof p.command_id === 'string' ? p.command_id : '';
        if (cmd === 'worldview.focusEvent' && typeof p.event_id === 'string') {
          const eid = p.event_id;
          const cam = rendererRef.current?.focusEvent(eid, { instant: reducedMotion }) ?? null;
          setStatusNote(`Focused ${eid} (via Gateway command)`);
          void refreshState();
          if (api && cmdId) {
            void api.ackCommand(activeSid, cmdId, true, cam, `Visibly focused ${eid}`).catch(() => {});
          }
        } else if (cmd === 'worldview.setLayerVisibility' && typeof p.layer_id === 'string' && typeof p.visible === 'boolean') {
          const lid = p.layer_id;
          const vis = p.visible;
          rendererRef.current?.setLayerVisibility(lid, vis);
          setStatusNote(`Layer ${lid} ${vis ? 'shown' : 'hidden'} (via Gateway command)`);
          void refreshState();
          if (api && cmdId) {
            void api.ackCommand(activeSid, cmdId, true, null, `Layer ${lid} visibility set to ${vis}`).catch(() => {});
          }
        }
      }
    });
  }, [gateway, api, activeSid, refreshState, reducedMotion]);

  const visibleEvents = useMemo(() => {
    if (!state) return [];
    return state.events.filter((ev) => state.visible_layers[ev.layer_id] !== false);
  }, [state]);

  const selected = state?.selected_event ?? null;
  const seismicVisible = state?.visible_layers?.seismic !== false;

  return (
    <section className="wv-root" aria-label="Worldview Geospatial Pane" data-session-id={activeSid}>
      <header className="wv-toolbar">
        <div className="wv-title-group">
          <Globe size={15} aria-hidden="true" />
          <span className="wv-title">Worldview</span>
          <span className="wv-badge wv-badge-fixture" title="Deterministic offline fixture data — not live external telemetry">
            {state?.is_live ? 'Live Feed' : 'Fixture Data · Not Live'}
          </span>
          <span className="wv-badge wv-badge-engine">
            {webglReady ? 'Three.js' : 'List Mode (No WebGL)'}
          </span>
        </div>
        <div className="wv-actions">
          <button
            type="button"
            className="wv-btn"
            aria-pressed={seismicVisible}
            onClick={() => void handleToggleLayer('seismic', !seismicVisible)}
            disabled={loading || !state}
          >
            {seismicVisible ? <Eye size={13} aria-hidden="true" /> : <EyeOff size={13} aria-hidden="true" />}
            <span>Seismic</span>
          </button>
          <button
            type="button"
            className="wv-btn"
            aria-label="Refresh Worldview state"
            onClick={() => void refreshState()}
            disabled={loading}
          >
            <RefreshCw size={13} aria-hidden="true" />
          </button>
        </div>
      </header>

      {error ? (
        <div className="wv-banner wv-banner-error" role="alert">
          <AlertTriangle size={14} aria-hidden="true" />
          <span>{error}</span>
        </div>
      ) : null}

      <div className="wv-body">
        <div className="wv-globe-stage">
          {webglReady ? (
            <>
              <div ref={canvasHostRef} className="wv-canvas-host" data-testid="worldview-globe-host" />
              {loading && !state ? <div className="wv-overlay-msg wv-overlay-float">Loading offline globe…</div> : null}
            </>
          ) : (
            <div className="wv-fallback" role="status">
              <Globe size={20} aria-hidden="true" />
              <p>WebGL is unavailable in this viewport. Use the keyboard-accessible event list below to inspect and focus sourced events.</p>
            </div>
          )}
          {statusNote ? <div className="wv-status-pill" aria-live="polite">{statusNote}</div> : null}
        </div>

        <div className="wv-sidebar-panels">
          <div className="wv-events-section">
            <div className="wv-section-head">
              <span>Sourced Events ({visibleEvents.length})</span>
              {!seismicVisible ? <span className="wv-muted">Seismic layer hidden</span> : null}
            </div>
            {loading && !state ? (
              <p className="wv-empty">Loading fixture events…</p>
            ) : visibleEvents.length === 0 ? (
              <p className="wv-empty">
                {seismicVisible ? 'No geographic events available.' : 'Seismic layer is hidden. Toggle Seismic above to view events.'}
              </p>
            ) : (
              <ul className="wv-event-list" role="listbox" aria-label="Worldview geographic events">
                {visibleEvents.map((ev) => {
                  const isSel = ev.event_id === state?.selected_event_id;
                  return (
                    <li key={ev.event_id} role="option" aria-selected={isSel}>
                      <button
                        type="button"
                        className={`wv-event-row${isSel ? ' is-selected' : ''}`}
                        data-event-id={ev.event_id}
                        onClick={() => void handleSelectEvent(ev.event_id)}
                      >
                        <MapPin size={13} aria-hidden="true" className="wv-pin" />
                        <span className="wv-event-main">
                          <span className="wv-event-title">{ev.title}</span>
                          <span className="wv-event-meta">
                            {ev.latitude.toFixed(2)}°, {ev.longitude.toFixed(2)}° · {ev.location_precision} · {freshnessLabel(ev)}
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="wv-detail-section" aria-label="Selected event provenance">
            <div className="wv-section-head">
              <span>Selected Event &amp; Provenance</span>
            </div>
            {!selected ? (
              <p className="wv-empty">Select a marker on the globe or choose an event from the list to inspect its source, timestamps, and precision.</p>
            ) : (
              <div className="wv-detail-card" data-selected-event-id={selected.event_id}>
                <div className="wv-detail-title">{selected.title}</div>
                <p className="wv-detail-summary">{selected.summary}</p>
                {(!selected.source.available || selected.freshness_status === 'stale' || selected.observed_at === null) ? (
                  <div className="wv-disclosure-warn">
                    <ShieldAlert size={13} aria-hidden="true" />
                    <span>
                      {selected.freshness_status === 'stale'
                        ? 'Stale record: historical fixture data, not recent.'
                        : !selected.source.available
                          ? 'Source unavailable: upstream provenance is missing/unverified.'
                          : 'Observation time is unknown and intentionally not fabricated.'}
                    </span>
                  </div>
                ) : null}
                <dl className="wv-meta-grid">
                  <dt>Event ID</dt><dd><code>{selected.event_id}</code></dd>
                  <dt>Coordinates</dt><dd>{selected.latitude.toFixed(3)}, {selected.longitude.toFixed(3)} ({selected.location_precision})</dd>
                  <dt>Source</dt>
                  <dd>
                    {selected.source.available ? selected.source.name : 'Unavailable (unverified fixture)'}
                    {selected.source.url ? <> · <span className="wv-url">{selected.source.url}</span></> : null}
                  </dd>
                  <dt>Observed</dt><dd>{selected.observed_at ?? 'Unknown (not fabricated)'}</dd>
                  <dt>Published</dt><dd>{selected.published_at ?? 'Unknown'}</dd>
                  <dt>Ingested</dt><dd>{selected.ingested_at}</dd>
                  <dt>Freshness</dt><dd>{selected.freshness_status}</dd>
                  <dt>Verification</dt><dd>{selected.verification_status} {selected.is_fixture ? '(Offline Fixture — Not Live)' : ''}</dd>
                </dl>
              </div>
            )}
          </div>
        </div>
      </div>

      <footer className="wv-footer">
        <span>
          Attribution: <code>kevtoe/worldview</code> (MIT License, Copyright (c) 2026 Kevin (Khoa) To) · Offline fixture slice · Swappable GlobeRenderer
        </span>
      </footer>
    </section>
  );
}
