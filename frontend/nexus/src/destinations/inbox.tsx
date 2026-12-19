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
import type { ChannelDraft } from '../gateway/types';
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

const description = 'This Inbox shows results that this profile\u2019s scheduled jobs send here. Check a job\u2019s delivery settings and recent runs in Routines.';
const draftsDescription = 'Outbound channel drafts queued for owner review appear here so you can edit, approve and send, or discard them.';

export default function Page({ gateway, go, back }: PageProps) {
  const api = gateway.destinations;
  const canDrafts = typeof gateway.listChannelDrafts === 'function';
  const [tab, setTab] = useState<'results' | 'drafts'>('results');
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

  // G15 channel outbox drafts state
  const [drafts, setDrafts] = useState<ChannelDraft[] | null>(null);
  const [draftsBusy, setDraftsBusy] = useState(false);
  const [draftsFailed, setDraftsFailed] = useState(false);
  const [selectedDraft, setSelectedDraft] = useState<ChannelDraft | null>(null);
  const [editRecipient, setEditRecipient] = useState('');
  const [editBody, setEditBody] = useState('');
  const [discardReason, setDiscardReason] = useState('');
  const [draftActing, setDraftActing] = useState(false);
  const [draftError, setDraftError] = useState('');
  const [draftNotice, setDraftNotice] = useState('');

  useLayoutEffect(() => {
    source.current = api;
    lastRow.current = null;
    marked.current = false;
    setItems(null);
    setSelected(null);
    setDetail(null);
    setMarkFailed(false);
    setDrafts(null);
    setSelectedDraft(null);
    setDraftError('');
    setDraftNotice('');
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
    if (!gateway.listChannelDrafts) return;
    let current = true;
    setDraftsBusy(true);
    setDraftsFailed(false);
    gateway.listChannelDrafts('queued_for_approval', 50)
      .then((rows) => {
        if (!current) return;
        setDrafts(rows);
        setSelectedDraft((prev) => {
          if (!prev) return null;
          return rows.find((r) => r.messageId === prev.messageId) ?? null;
        });
      })
      .catch(() => { if (current) setDraftsFailed(true); })
      .finally(() => { if (current) setDraftsBusy(false); });
    return () => { current = false; };
  }, [gateway, revision]);

  function openDraft(draft: ChannelDraft) {
    setSelectedDraft(draft);
    setEditRecipient(draft.recipient);
    setEditBody(draft.body);
    setDiscardReason('');
    setDraftError('');
    setDraftNotice('');
  }

  async function saveDraft() {
    if (!selectedDraft || !gateway.updateChannelDraft) return;
    const recipient = editRecipient.trim();
    const body = editBody.trim();
    if (!recipient || !body) {
      setDraftError('Recipient and message body are required.');
      return;
    }
    setDraftActing(true);
    setDraftError('');
    setDraftNotice('');
    try {
      const updated = await gateway.updateChannelDraft(selectedDraft.messageId, { recipient, body });
      setSelectedDraft(updated);
      setEditRecipient(updated.recipient);
      setEditBody(updated.body);
      setDrafts((rows) => rows?.map((r) => r.messageId === updated.messageId ? updated : r) ?? [updated]);
      setDraftNotice('Draft saved.');
    } catch (err) {
      setDraftError(err instanceof Error ? err.message : 'Could not save draft.');
    } finally {
      setDraftActing(false);
    }
  }

  async function approveDraft() {
    if (!selectedDraft || !gateway.approveChannelDraft) return;
    setDraftActing(true);
    setDraftError('');
    setDraftNotice('');
    try {
      const sent = await gateway.approveChannelDraft(selectedDraft.messageId, false);
      setDrafts((rows) => rows?.filter((r) => r.messageId !== selectedDraft.messageId) ?? []);
      setSelectedDraft(null);
      setDraftNotice(sent.status === 'sent' ? 'Draft approved and sent.' : 'Draft updated (' + sent.status + ').');
      refresh(v => v + 1);
    } catch (err) {
      setDraftError(err instanceof Error ? err.message : 'Could not approve draft.');
    } finally {
      setDraftActing(false);
    }
  }

  async function discardDraft() {
    if (!selectedDraft || !gateway.discardChannelDraft) return;
    setDraftActing(true);
    setDraftError('');
    setDraftNotice('');
    try {
      await gateway.discardChannelDraft(selectedDraft.messageId, discardReason);
      setDrafts((rows) => rows?.filter((r) => r.messageId !== selectedDraft.messageId) ?? []);
      setSelectedDraft(null);
      setDiscardReason('');
      setDraftNotice('Draft discarded.');
      refresh(v => v + 1);
    } catch (err) {
      setDraftError(err instanceof Error ? err.message : 'Could not discard draft.');
    } finally {
      setDraftActing(false);
    }
  }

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
      if (e.key.toLowerCase() === 'r' && !busy && !draftsBusy) { e.preventDefault(); refresh(v => v + 1); }
      if (e.key === 'Escape') {
        if (selected) { e.preventDefault(); setSelected(null); }
        else if (selectedDraft) { e.preventDefault(); setSelectedDraft(null); }
      }
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [busy, draftsBusy, selected, selectedDraft]);

  const activeBusy = tab === 'drafts' ? draftsBusy : busy;
  const label = activeBusy ? 'Refreshing\u2026' : 'Refresh';
  const error = selected ? 'Job result unavailable' : 'Inbox unavailable';
  const loaded = source.current !== api ? null : selected ? detail : items;
  const pendingDraftCount = drafts?.length ?? 0;
  const draftDirty = !!selectedDraft && (
    editRecipient.trim() !== selectedDraft.recipient.trim() ||
    editBody.trim() !== selectedDraft.body.trim()
  );

  return <section className="nd-inbox" aria-label="Inbox">
    <div className="inbox-stage">
      <header>
        {tab === 'results' && selected && <button className="ib-back" autoFocus onClick={() => setSelected(null)}><ArrowLeft size={14}/> Inbox</button>}
        {tab === 'drafts' && selectedDraft && <button className="ib-back" autoFocus onClick={() => { setSelectedDraft(null); setDraftError(''); }}><ArrowLeft size={14}/> Drafts</button>}
        <h1>
          {tab === 'results'
            ? (selected ? selected.job_name : 'Inbox')
            : (selectedDraft ? selectedDraft.channel + ' draft' : 'Drafts')}
        </h1>
        <button className="ib-refresh" title={label} aria-label={label} disabled={activeBusy} onClick={() => refresh(v => v + 1)}>
          {activeBusy ? <LoaderCircle size={16}/> : <RefreshCw size={16}/>}
        </button>
        {canDrafts && !selected && !selectedDraft && <div className="ib-tabs" role="tablist" aria-label="Inbox sections">
          <button type="button" role="tab" aria-selected={tab === 'results'} data-active={tab === 'results'} onClick={() => { setTab('results'); setDraftNotice(''); }}>
            Results
          </button>
          <button type="button" role="tab" aria-selected={tab === 'drafts'} data-active={tab === 'drafts'} onClick={() => { setTab('drafts'); setDraftError(''); }}>
            Drafts{pendingDraftCount > 0 ? <span className="ib-badge">{pendingDraftCount}</span> : null}
          </button>
        </div>}
        {tab === 'results'
          ? (selected
            ? <p>{new Date(selected.delivered_at * 1000).toLocaleString()} {(detail?.running ?? selected.running) && <span className="ib-running">Running</span>}</p>
            : !!items?.length && <p>{description}</p>)
          : (selectedDraft
            ? <p>Queued {selectedDraft.createdAt ? new Date(selectedDraft.createdAt * 1000).toLocaleString() : 'recently'} \u00b7 <span className="ib-running">{selectedDraft.status}</span>{selectedDraft.dryRun ? ' \u00b7 dry run' : ''}</p>
            : !!drafts?.length && <p>{draftsDescription}</p>)}
      </header>
      <div className="inbox-body" aria-busy={activeBusy}>
        {tab === 'results' ? <>
          {markFailed && <p role="alert">Could not mark the result as read.</p>}
          {loaded && failed && <p role="alert">Refresh failed. Showing the last loaded {selected ? 'result' : 'inbox'}.</p>}
          {!loaded ? <div className="ib-state" role="status">
            {failed ? <><strong>{error}</strong><button disabled={busy} onClick={() => refresh(v => v + 1)}>Retry</button>
              {!selected && <button onClick={back}>Back</button>}</> : selected ? 'Loading result\u2026' : 'Loading inbox\u2026'}
          </div> : selected && detail ? <article key={selected.delivery_id}>
            <div>{detail.result || (detail.running ? 'Waiting for a response\u2026' : 'Finished without a response.')}</div>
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
                  <span className="ib-preview">{item.preview || (item.running ? 'Waiting for a response\u2026' : 'Finished without a response.')}</span>
                </span>
              </button>
            </li>)}</ul>
          </div>}
        </> : <>
          {draftError && <p role="alert">{draftError}</p>}
          {draftNotice && <p className="ib-notice" role="status">{draftNotice}</p>}
          {drafts && draftsFailed && <p role="alert">Refresh failed. Showing the last loaded drafts.</p>}
          {!drafts ? <div className="ib-state" role="status">
            {draftsFailed ? <><strong>Drafts unavailable</strong><button disabled={draftsBusy} onClick={() => refresh(v => v + 1)}>Retry</button></> : 'Loading drafts\u2026'}
          </div> : selectedDraft ? <article className="ib-draft-editor" key={selectedDraft.messageId}>
            <label className="ib-field">
              <span>Recipient ({selectedDraft.channel})</span>
              <input
                type="text"
                value={editRecipient}
                disabled={draftActing || !gateway.updateChannelDraft}
                onChange={(e) => setEditRecipient(e.target.value)}
              />
            </label>
            <label className="ib-field">
              <span>Message</span>
              <textarea
                rows={8}
                value={editBody}
                disabled={draftActing || !gateway.updateChannelDraft}
                onChange={(e) => setEditBody(e.target.value)}
              />
            </label>
            <label className="ib-field">
              <span>Discard reason (optional)</span>
              <input
                type="text"
                placeholder="Why this draft is being discarded"
                value={discardReason}
                disabled={draftActing || !gateway.discardChannelDraft}
                onChange={(e) => setDiscardReason(e.target.value)}
              />
            </label>
            <div className="ib-draft-actions">
              {gateway.updateChannelDraft && (
                <button type="button" disabled={draftActing || !draftDirty || !editRecipient.trim() || !editBody.trim()} onClick={() => void saveDraft()}>
                  Save changes
                </button>
              )}
              {gateway.approveChannelDraft && (
                <button
                  type="button"
                  className="ib-approve"
                  disabled={draftActing || draftDirty}
                  title={draftDirty ? 'Save edits before approving and sending' : 'Approve and send this draft'}
                  onClick={() => void approveDraft()}
                >
                  Approve &amp; send
                </button>
              )}
              {gateway.discardChannelDraft && (
                <button type="button" className="ib-discard" disabled={draftActing} onClick={() => void discardDraft()}>
                  Discard
                </button>
              )}
            </div>
          </article> : !drafts.length ? <div className="ib-state">
            <strong>No drafts awaiting review</strong>
            <p>{draftsDescription}</p>
          </div> : <div className="ib-scroll">
            <ul>{drafts.map(draft => <li key={draft.messageId}>
              <button className="ib-row" data-unread="true" data-draft-id={draft.messageId} onClick={() => openDraft(draft)}>
                <span className="ib-dot" role="status" aria-label="Pending review"/>
                <span className="ib-copy">
                  <span className="ib-line">
                    <span className="ib-channel">{draft.channel}</span>
                    <span className="ib-name">{draft.recipient}</span>
                    {draft.dryRun && <span className="ib-running">Dry run</span>}
                    {draft.createdAt > 0 && <time title={new Date(draft.createdAt * 1000).toLocaleString()}>{age(draft.createdAt, now)}</time>}
                  </span>
                  <span className="ib-preview">{draft.body || '(empty draft)'}</span>
                </span>
              </button>
            </li>)}</ul>
          </div>}
        </>}
      </div>
    </div>
  </section>;
}
