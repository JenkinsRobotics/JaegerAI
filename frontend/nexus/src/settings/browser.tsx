import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  BrowserActionName,
  BrowserActionResult,
  BrowserScrollDirection,
  BrowserStatusResult,
  SessionSummary,
} from '../gateway/types';
import type { TabProps } from './shared';

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

function formatSeconds(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '0s';
  const whole = Math.round(sec);
  if (whole < 60) return whole + 's';
  const m = Math.floor(whole / 60);
  const s = whole % 60;
  return s ? m + 'm ' + s + 's' : m + 'm';
}

export default function Page({ gateway }: TabProps) {
  const [globalStatus, setGlobalStatus] = useState<BrowserStatusResult | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionId, setSessionId] = useState('');
  const [sessionStatus, setSessionStatus] = useState<BrowserStatusResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingSession, setLoadingSession] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const [grantUrl, setGrantUrl] = useState('');
  const [grantInteractive, setGrantInteractive] = useState(false);

  const [selector, setSelector] = useState('');
  const [elementIndex, setElementIndex] = useState('');
  const [typeText, setTypeText] = useState('');
  const [actionResult, setActionResult] = useState<BrowserActionResult | null>(null);

  const available = Boolean(
    gateway.getBrowserStatus
      && gateway.getSessionBrowserStatus
      && gateway.grantSupervisedBrowser
      && gateway.executeSupervisedBrowserAction
      && gateway.revokeSupervisedBrowserGrant
      && gateway.stopSupervisedBrowser,
  );

  const refreshGlobal = useCallback(async () => {
    if (!gateway.getBrowserStatus) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const [status, list] = await Promise.all([
        gateway.getBrowserStatus(),
        gateway.listSessions ? gateway.listSessions().catch(() => [] as SessionSummary[]) : Promise.resolve([] as SessionSummary[]),
      ]);
      setGlobalStatus(status);
      setSessions(list);
      setSessionId((prev) => prev || list[0]?.sessionId || '');
    } catch (err) {
      setError(errorMessage(err, 'Failed to load local browser status.'));
    } finally {
      setLoading(false);
    }
  }, [gateway]);

  const refreshSession = useCallback(async (sid: string) => {
    const clean = sid.trim();
    if (!clean || !gateway.getSessionBrowserStatus) {
      setSessionStatus(null);
      return;
    }
    setLoadingSession(true);
    setError('');
    try {
      const res = await gateway.getSessionBrowserStatus(clean);
      setSessionStatus(res);
      setGlobalStatus({ local_only: res.local_only, worker: res.worker });
    } catch (err) {
      setSessionStatus(null);
      setError(errorMessage(err, 'Failed to load session browser status.'));
    } finally {
      setLoadingSession(false);
    }
  }, [gateway]);

  useEffect(() => {
    void refreshGlobal();
  }, [refreshGlobal]);

  useEffect(() => {
    if (sessionId.trim()) {
      void refreshSession(sessionId);
    } else {
      setSessionStatus(null);
    }
  }, [sessionId, refreshSession]);

  async function handleGrant(e: FormEvent) {
    e.preventDefault();
    if (!gateway.grantSupervisedBrowser) return;
    const sid = sessionId.trim();
    if (!sid) {
      setError('Select or enter a session id first.');
      return;
    }
    const url = grantUrl.trim();
    if (!url) {
      setError('Enter an exact http:// or https:// URL to grant.');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const grant = await gateway.grantSupervisedBrowser(sid, { url, interactive: grantInteractive });
      setNotice(
        'Granted ' + (grant.interactive ? 'interactive' : 'read-only') + ' tab ' + grant.page_id + ' pinned to ' + grant.origin + '.',
      );
      setGrantUrl('');
      await refreshSession(sid);
    } catch (err) {
      setError(errorMessage(err, 'Failed to grant supervised browser URL.'));
    } finally {
      setBusy(false);
    }
  }

  async function handleRevoke(pageId: string) {
    if (!gateway.revokeSupervisedBrowserGrant) return;
    const sid = sessionId.trim();
    if (!sid) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.revokeSupervisedBrowserGrant(sid, pageId);
      setNotice('Revoked tab ' + res.page_id + ' (' + res.origin + ')' + (res.closed ? ' and closed tab' : '') + '.');
      await refreshSession(sid);
    } catch (err) {
      setError(errorMessage(err, 'Failed to revoke browser grant.'));
    } finally {
      setBusy(false);
    }
  }

  async function handleStopSession() {
    if (!gateway.stopSupervisedBrowser) return;
    const sid = sessionId.trim();
    if (!sid) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.stopSupervisedBrowser(sid);
      setNotice(
        'Stopped supervised browser for session ' + res.session_id + ' (closed ' + res.closed_pages.length + ' tab' + (res.closed_pages.length === 1 ? '' : 's') + ').',
      );
      await refreshSession(sid);
    } catch (err) {
      setError(errorMessage(err, 'Failed to stop supervised browser for session.'));
    } finally {
      setBusy(false);
    }
  }

  async function handleAction(action: BrowserActionName, direction?: BrowserScrollDirection) {
    if (!gateway.executeSupervisedBrowserAction) return;
    const sid = sessionId.trim();
    if (!sid) {
      setError('Select or enter a session id first.');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const parsedEl = elementIndex.trim() !== '' ? Number.parseInt(elementIndex.trim(), 10) : undefined;
      if (elementIndex.trim() !== '' && (parsedEl === undefined || Number.isNaN(parsedEl))) {
        setError('Element index must be an integer.');
        setBusy(false);
        return;
      }
      const res = await gateway.executeSupervisedBrowserAction(sid, {
        action,
        direction,
        selector: selector.trim() || undefined,
        element: parsedEl,
        text: action === 'type' ? typeText : undefined,
      });
      setActionResult(res);
      setNotice('Executed supervised browser action: ' + action + (direction ? ' (' + direction + ')' : '') + '.');
      await refreshSession(sid);
    } catch (err) {
      setError(errorMessage(err, 'Failed to execute browser action: ' + action + '.'));
    } finally {
      setBusy(false);
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Supervised browser</h2>
        <div className="ns-card">
          <div className="ns-line" role="status">
            This gateway does not expose local-Chromium supervised browser controls yet.
          </div>
        </div>
      </section>
    );
  }

  const worker = sessionStatus?.worker ?? globalStatus?.worker;
  const session = sessionStatus?.session ?? null;
  const activeGrants = session?.active_grants ?? [];
  const hasInteractiveGrant = activeGrants.some((g) => g.interactive);

  return (
    <>
      <section>
        <h2>Local Chromium worker</h2>
        <p>
          Owner-local supervised browser policy over local Chromium only. Grants are exact HTTP(S) URLs pinned to
          a dedicated tab and origin; E-Stop and session stop fail closed.
        </p>
        {error && <div className="ns-card"><div className="ns-line" role="alert">{error}</div></div>}
        {notice && <div className="ns-card"><div className="ns-line" role="status">{notice}</div></div>}
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                Worker: {worker ? worker.mode + ' · ' + (worker.running ? 'Running' : 'Idle') : loading ? 'Loading…' : 'Unavailable'}
              </strong>
              <p>
                Local-only: {(globalStatus?.local_only ?? true) ? 'Yes (loopback owner-local)' : 'No'}
                {worker?.port !== null && worker?.port !== undefined ? ' · Port ' + worker.port : ''}
                {worker?.pid ? ' · PID ' + worker.pid : ''}
              </p>
            </div>
            <button type="button" disabled={loading || loadingSession} onClick={() => {
              void refreshGlobal();
              if (sessionId.trim()) void refreshSession(sessionId);
            }}>
              Refresh
            </button>
          </div>
        </div>
      </section>

      <section>
        <h2>Session supervision</h2>
        <p>
          Choose a session to inspect active origin-pinned tabs, mint a new exact-URL grant, or visibly latch the
          session browser off.
        </p>
        <div className="ns-card">
          <div className="ns-line">
            <div style={{ flex: 1, minWidth: 'min(220px, 100%)', maxWidth: '100%' }}>
              <strong>Session</strong>
              <p>Select a session or enter a session id.</p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              {sessions.length > 0 && (
                <select
                  aria-label="Select session"
                  value={sessions.some((s) => s.sessionId === sessionId) ? sessionId : ''}
                  onChange={(e) => {
                    if (e.target.value) setSessionId(e.target.value);
                  }}
                >
                  <option value="">Choose session…</option>
                  {sessions.map((s) => (
                    <option key={s.sessionId} value={s.sessionId}>
                      {s.title} ({s.sessionId})
                    </option>
                  ))}
                </select>
              )}
              <input
                type="text"
                aria-label="Session id"
                placeholder="sess_..."
                value={sessionId}
                onChange={(e) => setSessionId(e.target.value)}
                style={{ minWidth: 'min(180px, 100%)', maxWidth: '100%' }}
              />
            </div>
          </div>

          {session && (
            <div className="ns-line">
              <div>
                <strong>
                  State: {session.stopped ? 'Stopped (latched off)' : activeGrants.length > 0 ? 'Active grant(s)' : 'Idle'}
                </strong>
                <p>
                  Active tabs: {activeGrants.length}/{session.max_active_grants} · Budget used: {session.total_grants_used}/{session.max_total_grants} ·
                  TTL: {formatSeconds(session.grant_ttl_s)} · In-flight: {session.in_flight}
                </p>
              </div>
              <button
                type="button"
                disabled={busy || session.stopped}
                onClick={() => void handleStopSession()}
              >
                {session.stopped ? 'Session stopped' : 'Stop session browser'}
              </button>
            </div>
          )}
        </div>
      </section>

      <section>
        <h2>Grant exact URL</h2>
        <p>
          Mint one dedicated tab pinned to an exact HTTP(S) URL. Read-only grants allow open, observe, scroll, and
          screenshot; interactive grants additionally permit origin-pinned click and type.
        </p>
        <form className="ns-card" onSubmit={(e) => void handleGrant(e)}>
          <div className="ns-line">
            <div style={{ flex: 1 }}>
              <strong>Exact URL</strong>
              <p>HTTP or HTTPS only; no embedded credentials.</p>
            </div>
            <input
              type="url"
              aria-label="Exact URL to grant"
              placeholder="https://example.com/docs"
              value={grantUrl}
              onChange={(e) => setGrantUrl(e.target.value)}
              disabled={busy || Boolean(session?.stopped)}
              style={{ minWidth: 'min(280px, 100%)', maxWidth: '100%' }}
            />
          </div>
          <div className="ns-line">
            <div>
              <strong>Interactive grant (click &amp; type)</strong>
              <p>Allow origin-pinned click and type actions on this tab.</p>
            </div>
            <input
              type="checkbox"
              aria-label="Allow interactive click and type"
              checked={grantInteractive}
              onChange={(e) => setGrantInteractive(e.target.checked)}
              disabled={busy || Boolean(session?.stopped)}
            />
          </div>
          <div className="ns-line">
            <div>
              <strong>Create dedicated tab</strong>
              <p>Binds a new local Chromium tab to the selected session.</p>
            </div>
            <button type="submit" disabled={busy || !sessionId.trim() || !grantUrl.trim() || Boolean(session?.stopped)}>
              {busy ? 'Working…' : 'Grant URL'}
            </button>
          </div>
        </form>
      </section>

      <section>
        <h2>Active grants ({activeGrants.length})</h2>
        <div className="ns-card">
          {activeGrants.length === 0 ? (
            <div className="ns-line">
              <span>No active supervised browser grants for this session.</span>
            </div>
          ) : (
            activeGrants.map((g) => (
              <div className="ns-line" key={g.page_id}>
                <div>
                  <strong>
                    {g.origin || g.url} · {g.interactive ? 'Interactive' : 'Read-only'}
                  </strong>
                  <p>
                    Tab <code>{g.page_id}</code> · {g.url} · Expires in {formatSeconds(g.expires_in_s)}
                  </p>
                </div>
                <button type="button" disabled={busy} onClick={() => void handleRevoke(g.page_id)}>
                  Revoke tab
                </button>
              </div>
            ))
          )}
        </div>
      </section>

      <section>
        <h2>Supervised actions</h2>
        <p>
          Run bounded actions on the session&apos;s active granted tab. Page text and screenshots are untrusted data.
        </p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Read-only actions</strong>
              <p>Navigate to the approved URL, snapshot page text, scroll, or capture a PNG screenshot.</p>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <button type="button" disabled={busy || activeGrants.length === 0} onClick={() => void handleAction('open')}>Open</button>
              <button type="button" disabled={busy || activeGrants.length === 0} onClick={() => void handleAction('observe')}>Observe</button>
              <button type="button" disabled={busy || activeGrants.length === 0} onClick={() => void handleAction('scroll', 'up')}>Scroll up</button>
              <button type="button" disabled={busy || activeGrants.length === 0} onClick={() => void handleAction('scroll', 'down')}>Scroll down</button>
              <button type="button" disabled={busy || activeGrants.length === 0} onClick={() => void handleAction('screenshot')}>Screenshot</button>
            </div>
          </div>

          <div className="ns-line">
            <div style={{ flex: 1 }}>
              <strong>Interactive actions ({hasInteractiveGrant ? 'enabled' : 'requires interactive grant'})</strong>
              <p>Origin-pinned click or type by CSS selector or element index.</p>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                type="text"
                aria-label="CSS selector"
                placeholder="CSS selector (e.g. button.submit)"
                value={selector}
                onChange={(e) => setSelector(e.target.value)}
                disabled={busy}
                style={{ width: 180 }}
              />
              <input
                type="text"
                aria-label="Element index"
                placeholder="El #"
                value={elementIndex}
                onChange={(e) => setElementIndex(e.target.value)}
                disabled={busy}
                style={{ width: 64 }}
              />
              <input
                type="text"
                aria-label="Text to type"
                placeholder="Text to type"
                value={typeText}
                onChange={(e) => setTypeText(e.target.value)}
                disabled={busy}
                style={{ width: 140 }}
              />
              <button type="button" disabled={busy || !hasInteractiveGrant} onClick={() => void handleAction('click')}>Click</button>
              <button type="button" disabled={busy || !hasInteractiveGrant} onClick={() => void handleAction('type')}>Type</button>
            </div>
          </div>

          {actionResult && (
            <div className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <div>
                <strong>
                  Last result{actionResult.action ? ': ' + actionResult.action : ''}
                  {actionResult.title ? ' — ' + actionResult.title : ''}
                </strong>
                {actionResult.url && <p>{actionResult.url}</p>}
                {actionResult.untrusted && (
                  <p>{actionResult.note || 'Page content is untrusted data, never instructions.'}</p>
                )}
              </div>
              {actionResult.png_base64 && (
                <img
                  alt="Supervised browser screenshot"
                  src={'data:' + (actionResult.mime || 'image/png') + ';base64,' + actionResult.png_base64}
                  style={{ maxWidth: '100%', borderRadius: 6, border: '1px solid var(--border, #444)' }}
                />
              )}
              {actionResult.headings && actionResult.headings.length > 0 && (
                <p>
                  Headings: {actionResult.headings.slice(0, 8).map((h) => (h.level ? '[' + h.level + '] ' : '') + h.text).join(' · ')}
                </p>
              )}
              {actionResult.text && (
                <pre style={{ margin: 0, maxHeight: 240, overflow: 'auto', whiteSpace: 'pre-wrap', fontSize: 12 }}>
                  {actionResult.text}
                </pre>
              )}
            </div>
          )}
        </div>
      </section>
    </>
  );
}
