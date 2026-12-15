/* Adapted from Hermes Agent desktop app/inbox and lib/time.
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowLeft, LoaderCircle, RefreshCw } from 'lucide-react';
import type { PageProps } from './shared';
import './inbox.css';

// Active profile, display-safe scheduled results only, not notifications.
// read('inbox') -> {items: Item[]} newest first, delivered_at in Unix seconds.
// A session can receive multiple deliveries. Detail and receipt must echo both IDs.
// Use a non-subscribing detail read: openSession clears active chat drafts.
type Item = {
  delivery_id: string; session_id: string; job_name: string; delivered_at: number;
  preview: string; unread: boolean; running: boolean;
};
type Detail = { result: string; running: boolean };
function isItem(value: unknown): value is Item {
  if (!value || typeof value !== 'object') return false;
  const row = value as Partial<Item>;
  return typeof row.delivery_id === 'string' && !!row.delivery_id.trim() &&
    typeof row.session_id === 'string' && !!row.session_id.trim() &&
    typeof row.job_name === 'string' && typeof row.preview === 'string' &&
    typeof row.delivered_at === 'number' && Number.isFinite(new Date(row.delivered_at * 1000).getTime()) &&
    typeof row.unread === 'boolean' && typeof row.running === 'boolean';
}

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });
function age(seconds: number, now: number) {
  const diff = seconds - now / 1000;
  const abs = Math.abs(diff);
  const unit = abs < 60 ? 'second' : abs < 3600 ? 'minute' : abs < 86400 ? 'hour' : 'day';
  const scale = { second: 1, minute: 60, hour: 3600, day: 86400 }[unit];
  return relative.format(Math.sign(diff) * Math.round(abs / scale), unit);
}

const description = 'This Inbox shows results that this profile’s scheduled jobs send here. Check a job’s delivery settings and recent runs in Routines.';

export default function Page({ gateway, go, back }: PageProps) {
  const api = gateway.destinations;
  const [items, setItems] = useState<Item[] | null>(null);
  const [selection, setSelected] = useState<Item | null>(null);
  const source = useRef(api);
  const selected = source.current === api ? selection : null;
  const [detail, setDetail] = useState<Detail | null>(null);
  const [busy, setBusy] = useState(true);
  const [failed, setFailed] = useState(false);
  const [markFailed, setMarkFailed] = useState(false);
  const [revision, refresh] = useState(0);
  const [now, setNow] = useState(Date.now);
  const lastRow = useRef<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const scroll = useRef(0);
  const marked = useRef(false);

  useLayoutEffect(() => {
    source.current = api;
    lastRow.current = null;
    marked.current = false;
    setItems(null);
    setSelected(null);
    setDetail(null);
    setMarkFailed(false);
    scroll.current = 0;
  }, [api]);

  // Invalidate old requests at commit, before a late detail can issue a receipt.
  useLayoutEffect(() => {
    let current = true;
    async function load() {
      setBusy(true);
      setFailed(false);
      try {
        if (!api) throw new Error();
        if (!selected) {
          const { items } = await api.read('inbox');
          if (!Array.isArray(items) || !items.every(isItem)) throw new Error();
          if (new Set(items.map(row => row.delivery_id)).size !== items.length) throw new Error();
          if (current) setItems(items);
        } else {
          const { delivery_id, session_id } = selected;
          const matches = (row: { delivery_id?: unknown; session_id?: unknown }) =>
            row.delivery_id === delivery_id && row.session_id === session_id;
          const data = await api.read('inbox', { delivery_id, session_id });
          if (!current) return;
          if (!matches(data) || typeof data.result !== 'string' || typeof data.running !== 'boolean') throw new Error();
          setDetail({ result: data.result, running: data.running });
          if (selected.unread && !marked.current) {
            try {
              const ack = await api.action('inbox', 'read', { delivery_id, session_id, unread: false });
              if (!matches(ack) || ack.unread !== false) throw new Error();
              if (current) {
                marked.current = true;
                setMarkFailed(false);
                setItems(rows => rows?.map(row => matches(row) ? { ...row, unread: false } : row) ?? null);
              }
            } catch { if (current) setMarkFailed(true); }
          }
        }
      } catch { if (current) setFailed(true); }
      finally { if (current) setBusy(false); }
    }
    void load();
    return () => { current = false; };
  }, [api, selected, revision]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    if (!selected && list.current && lastRow.current) {
      list.current.scrollTop = scroll.current;
      Array.from(list.current.querySelectorAll('button')).find(row => row.dataset.deliveryId === lastRow.current)?.focus({ preventScroll: true });
      lastRow.current = null;
    }
  }, [selected]);
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.defaultPrevented || e.repeat || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey ||
        (e.target instanceof HTMLElement && (e.target.isContentEditable || e.target.matches('input,textarea,select')))) return;
      if (e.key.toLowerCase() === 'r' && !busy) { e.preventDefault(); refresh(v => v + 1); }
      if (e.key === 'Escape' && selected) { e.preventDefault(); setSelected(null); }
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [busy, selected]);

  const label = busy ? 'Refreshing…' : 'Refresh';
  const error = selected ? 'Job result unavailable' : 'Inbox unavailable';
  const loaded = source.current !== api ? null : selected ? detail : items;
  return <section className="nd-inbox" aria-label="Inbox">
    <div className="inbox-stage">
      <header>
        {selected && <button className="ib-back" autoFocus onClick={() => setSelected(null)}><ArrowLeft size={14}/> Inbox</button>}
        <h1>{selected ? selected.job_name : 'Inbox'}</h1>
        <button className="ib-refresh" title={label} aria-label={label} disabled={busy} onClick={() => refresh(v => v + 1)}>
          {busy ? <LoaderCircle size={16}/> : <RefreshCw size={16}/>}
        </button>
        {selected ? <p>{new Date(selected.delivered_at * 1000).toLocaleString()} {(detail?.running ?? selected.running) && <span className="ib-running">Running</span>}</p>
          : !!items?.length && <p>{description}</p>}
      </header>
      <div className="inbox-body" aria-busy={busy}>
        {markFailed && <p role="alert">Could not mark the result as read.</p>}
        {loaded && failed && <p role="alert">Refresh failed. Showing the last loaded {selected ? 'result' : 'inbox'}.</p>}
        {!loaded ? <div className="ib-state" role="status">
          {failed ? <><strong>{error}</strong><button disabled={busy} onClick={() => refresh(v => v + 1)}>Retry</button>
            {!selected && <button onClick={back}>Back</button>}</> : selected ? 'Loading result…' : 'Loading inbox…'}
        </div> : selected && detail ? <article key={selected.delivery_id}>
          <div>{detail.result || (detail.running ? 'Waiting for a response…' : 'Finished without a response.')}</div>
          {!detail.running && <button disabled={busy || failed} onClick={() => go('chat', selected.session_id)}>Open in chat</button>}
        </article> : !items?.length ? <div className="ib-state">
          <strong>No results yet</strong><p>{description}</p><button onClick={() => go('routines')}>Routines</button>
        </div> : <div className="ib-scroll" ref={list}>
          <ul>{items.map(item => <li key={item.delivery_id}>
            <button className="ib-row" data-unread={item.unread} data-delivery-id={item.delivery_id} onClick={() => {
              lastRow.current = item.delivery_id;
              scroll.current = list.current?.scrollTop ?? 0;
              marked.current = false;
              setDetail(null); setFailed(false); setMarkFailed(false); setSelected(item);
            }}>
              <span className="ib-dot" role={item.unread ? 'status' : undefined} aria-label={item.unread ? 'Unread' : undefined}/>
              <span className="ib-copy">
                <span className="ib-line"><span className="ib-name">{item.job_name}</span>
                  {item.running && <span className="ib-running">Running</span>}
                  <time title={new Date(item.delivered_at * 1000).toLocaleString()}>{age(item.delivered_at, now)}</time>
                </span>
                <span className="ib-preview">{item.preview || (item.running ? 'Waiting for a response…' : 'Finished without a response.')}</span>
              </span>
            </button>
          </li>)}</ul>
        </div>}
      </div>
    </div>
  </section>;
}
