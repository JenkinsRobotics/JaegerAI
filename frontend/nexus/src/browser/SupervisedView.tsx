import { useEffect, useRef, useState } from 'react';
import type { BrowserActionInput, BrowserActionResult, BrowserStatusResult, Gateway } from '../gateway/types.ts';
import './supervised.css';

type Props<Id extends string | number> = { gateway: Gateway; sessionId: string; requestedUrl: string | null; requestSeq?: Id; onHandled?: (seq: Id) => void };
const sizes = ['1280x800', '1440x900', '390x844', '540x720', '720x540'] as const;

function origin(url: string) {
  try {
    const target = new URL(url);
    if (/^https?:$/.test(target.protocol) && !target.username && !target.password) return target.origin;
  } catch { /* An incomplete address is normal while editing. */ }
  return '';
}

export function SupervisedView<Id extends string | number>({ gateway, sessionId: sid, requestedUrl, requestSeq, onHandled }: Props<Id>) {
  const root = useRef<HTMLElement>(null);
  const generation = useRef(0);
  const viewer = useRef<HTMLDialogElement>(null);
  const [status, setStatus] = useState<BrowserStatusResult>();
  const [url, setUrl] = useState(requestedUrl ?? '');
  const [interactive, setInteractive] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [frame, setFrame] = useState<BrowserActionResult>();
  const [displayed, setDisplayed] = useState('');
  const lastImage = useRef('');
  const [controls, setControls] = useState<BrowserActionResult['elements']>();
  const [target, setTarget] = useState('');
  const [entry, setEntry] = useState('');
  const [refresh, setRefresh] = useState(0);
  const session = status?.session;
  const grants = session?.active_grants ?? [];
  const selected = grants.find(g => g.selected === true) ?? (grants.length === 1 && grants[0].selected === undefined ? grants[0] : undefined);
  const page = selected?.page_id;
  const workerMissing = status?.worker.mode === 'unavailable';
  const supported = !!(gateway.getSessionBrowserStatus && gateway.grantSupervisedBrowser &&
    gateway.executeSupervisedBrowserAction && gateway.revokeSupervisedBrowserGrant && gateway.stopSupervisedBrowser);

  useEffect(() => {
    if (!requestedUrl) return;
    setUrl(requestedUrl);
    setInteractive(false);
    setNotice('');
  }, [requestedUrl, requestSeq]);

  useEffect(() => {
    setControls(undefined);
    setEntry('');
    setTarget('');
  }, [page, selected?.paused]);

  async function action(input: BrowserActionInput, id = page) {
    if (!id) throw new Error('Choose a tab first.');
    const result = await gateway.executeSupervisedBrowserAction!(sid, {...input, page_id: id});
    if (!result.ok || result.page_id !== id) throw new Error('Gateway did not confirm this tab.');
    return result;
  }

  useEffect(() => {
    if (busy || !supported) return;
    const ticket = ++generation.current;
    let timer = 0;
    const current = () => ticket === generation.current;
    async function read() {
      if (!current()) return;
      let delay = 3500;
      try {
        if (document.hidden || !root.current?.getClientRects().length) {
          lastImage.current = ''; setFrame(undefined);
          setDisplayed('');
          return;
        }
        const next = await gateway.getSessionBrowserStatus!(sid);
        if (!current()) return;
        if (next.session?.session_id !== sid) throw new Error('Cannot confirm this conversation.');
        setStatus(next);
        const active = next.session.active_grants.find(g => g.page_id === page && g.selected !== false);
        if (!active || next.session.stopped) {
          lastImage.current = ''; setFrame(undefined);
          setDisplayed('');
          if (page && !next.session.stopped) setNotice('Tab expired, closed or changed. Select an active tab or grant a new one.');
          return;
        }
        if (active.opened === false) {
          lastImage.current = '';
          setFrame(undefined);
          setDisplayed('');
          setError('');
          delay = 1000;
          return;
        }
        const shot = await action({action:'screenshot'}, active.page_id);
        if (!current()) return;
        if (shot.mime !== 'image/png' || !shot.png_base64 || !shot.url || origin(shot.url) !== active.origin)
          throw new Error('No verified frame. Open the approved page or check the browser worker.');
        if (lastImage.current === shot.png_base64) setDisplayed(new Date().toLocaleTimeString());
        setFrame(shot);
        setError('');
        delay = 1250;
      } catch (e) {
        if (current()) {
          lastImage.current = ''; setFrame(undefined);
          setDisplayed('');
          setError(String(e));
        }
      } finally {
        if (current()) timer = window.setTimeout(read, delay);
      }
    }
    void read();
    return () => { generation.current++; window.clearTimeout(timer); };
  }, [gateway, sid, page, refresh, busy, supported]);

  async function run(label: string, fn: () => Promise<unknown>) {
    if (busy) return;
    ++generation.current;
    setBusy(label);
    lastImage.current = ''; setFrame(undefined);
    setDisplayed('');
    setError('');
    setNotice('');
    setControls(undefined);
    setEntry('');
    setTarget('');
    try {
      await fn();
    } catch (e) {
      setNotice(String(e));
    } finally {
      setBusy('');
      setRefresh(r => r + 1);
    }
  }

  function send(input: BrowserActionInput) {
    void run(input.action, async () => {
      const result = await action(input);
      if (selected?.paused && input.action !== 'resume') {
        setControls(result.elements ?? []);
        setTarget(String(result.elements?.[0]?.index ?? ''));
      }
    });
  }

  function allow() {
    void run('Opening approved page', async () => {
      const grant = await gateway.grantSupervisedBrowser!(sid, {url, interactive});
      if (requestSeq) onHandled?.(requestSeq);
      setUrl('');
      setInteractive(false);
      await action({action:'open'}, grant.page_id);
      setNotice('Page loaded. Waiting for a verified frame.');
    });
  }

  if (!supported) return <p className="nx-zone-empty">Connect to a local Gateway with supervised browser support.</p>;
  const site = origin(url);
  const size = frame?.viewport;
  const stopped = session?.stopped;
  return <section className="jg-watch" ref={root} aria-label="Supervised browser">
    <div className="jg-watch-row">
      <strong>{stopped ? 'Browser stopped' : selected?.paused ? 'Owner control' : page ? 'Agent access' : 'Browser'}</strong>
      {selected && <span>{selected.interactive ? 'Interactive' : 'Read only'} · {Math.ceil(selected.expires_in_s)}s left</span>}
      {!!grants.length && !stopped && <button className="jg-watch-stop" disabled={!!busy}
        onClick={() => void run('Stopping', () => gateway.stopSupervisedBrowser!(sid))}>Stop session</button>}
    </div>
    {stopped ? <p>This conversation’s browser is stopped. Start another chat to browse.</p> : <>
      {grants.length > 0 && <div className="jg-watch-row">{grants.map((g, i) =>
        <button key={g.page_id} disabled={!!busy} aria-pressed={page === g.page_id} title={g.url}
          onClick={() => void run('Selecting', () => action({action:'select'}, g.page_id))}>
          {i + 1} · {g.origin}
        </button>)}</div>}
      <fieldset disabled={!!busy}>
        <input type="url" aria-label="New tab URL" placeholder="Enter an https:// address for a new tab" value={url}
          onChange={e => { setUrl(e.target.value); setInteractive(false); }} />
        {url && <div className="jg-watch-consent">
          <strong>{site || 'Enter a valid HTTP or HTTPS address'}</strong>
          <p>Allow this chat to open this address, read and scroll the page, and capture frames
            {session ? ' for up to ' + session.grant_ttl_s + ' seconds' : ''}?</p>
          <small>Session {sid}</small>
          <label><input type="checkbox" checked={interactive} onChange={e => setInteractive(e.target.checked)} />
            Also allow clicks and typing on this origin</label>
          <div className="jg-watch-row">
            <button disabled={!site || !session || workerMissing} onClick={allow}>Allow once</button>
            <button onClick={() => { if (requestSeq) onHandled?.(requestSeq); setUrl(''); setInteractive(false); setNotice('Request denied. No new tab authorized.'); }}>Deny</button>
          </div>
        </div>}
      </fieldset>
      {workerMissing && <p role="alert">Browser worker unavailable. Install Playwright and Chromium in Jaeger’s environment and retry.</p>}
      {selected && <fieldset disabled={!!busy}>
        <div className="jg-watch-row">
          <button onClick={() => send({action:selected.paused ? 'resume' : 'pause'})}>{selected.paused ? 'Resume agent' : 'Pause & take over'}</button>
          <button onClick={() => void run('Revoking', () => gateway.revokeSupervisedBrowserGrant!(sid, selected.page_id))}>Revoke tab</button>
          <button onClick={() => send({action:'open'})}>Open original</button>
          {selected.interactive && (['back','forward','reload'] as const).map(a =>
            <button key={a} onClick={() => send({action:a})}>{a}</button>)}
          {(['up','down'] as const).map(direction =>
            <button key={direction} onClick={() => send({action:'scroll',direction})}>Scroll {direction}</button>)}
          <select aria-label="Browser viewport" value={size ? size.width + 'x' + size.height : ''}
            onChange={e => send({action:'resize',direction:e.target.value as typeof sizes[number]})}>
            <option disabled value="">Viewport</option>
            {sizes.map(s => <option key={s} value={s}>{s.replace('x',' × ')}</option>)}
          </select>
          {selected.paused && <button onClick={() => send({action:'observe'})}>Inspect controls</button>}
        </div>
        {selected.paused && controls && (controls.length ? <div className="jg-watch-row">
          <select aria-label="Page control" value={target} onChange={e => setTarget(e.target.value)}>
            {controls.map(c => <option key={c.index} value={c.index}>{c.tag} · {c.text || c.index}</option>)}
          </select>
          {selected.interactive && <>
            <button onClick={() => send({action:'click',element:Number(target)})}>Click</button>
            <input aria-label="Text for selected control" autoComplete="off" value={entry} placeholder="Non-sensitive text" onChange={e => setEntry(e.target.value)}/>
            <button onClick={() => send({action:'type',element:Number(target),text:entry})}>Type</button>
          </>}
        </div> : <p>No supported controls on this page.</p>)}
      </fieldset>}
    </>}
    {busy && <span role="status">{busy}…</span>}
    {!busy && !stopped && selected?.opened === false && <span role="status">Waiting for the approved page to open…</span>}
    {notice && <span role="status">{notice}</span>}
    {error && <div role="alert">{error} <button onClick={() => setRefresh(r => r + 1)}>Retry view</button></div>}
    {frame?.png_base64 && frame.page_id === page && !stopped && <>
      <small>{displayed ? 'Last frame ' + displayed : 'Loading frame'} · {frame.url}</small>
      <button className="jg-watch-preview" onClick={() => viewer.current?.showModal()} title="Expand live view">
      <img alt="Authorized Chromium viewport" src={'data:image/png;base64,' + frame.png_base64}
        onLoad={() => { lastImage.current = frame.png_base64 ?? ''; setDisplayed(new Date().toLocaleTimeString()); setNotice(n => n.startsWith('Page loaded.') ? '' : n); }}
        onError={() => {lastImage.current = ''; setFrame(undefined); setError('Frame could not be displayed.');}}/>
      </button>
      <dialog ref={viewer} aria-label="Live browser view">
        <div className="jg-watch-row"><strong>{selected?.origin}</strong><span>{displayed}</span>
          <button onClick={() => viewer.current?.close()}>Close</button>
        </div>
        <img alt="Expanded Chromium viewport" src={'data:image/png;base64,' + frame.png_base64} />
      </dialog>
    </>}
  </section>;
}
