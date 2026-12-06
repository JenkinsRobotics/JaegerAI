import { useEffect, useState } from 'react';

const root = '/workspace-api/v1/conversation-archive';
const date = (v?: number | null) => v ? new Date(v * 1000).toLocaleString() : 'Unknown';
const count = (n: number, label: string) => `${n.toLocaleString()} ${label}${n === 1 ? '' : 's'}`;
type Audit = {
  batch: number | null; sha256: string; conversations: number; messages: number; branch_points: number;
  archived: number; zip_entries: number; earliest?: number; latest?: number; added: number; revised: number;
  unchanged: number; older: number; attachments_available: number; attachments_unavailable: number;
  attachments_imported: number; extras_inventory: Record<string, number>;
};
type Hit = { revision: number; title: string; provider: string; message?: number; excerpt?: string };
type Message = { id: number; role: string; active: number; text: string; created?: number };
type Attachment = { id: number; name: string };
type Thread = {
  id: number; title: string; messages: Message[]; next_after: number | null; attachments: Attachment[];
  revisions: { id: number; updated?: number }[];
};
async function request(path: string, options: RequestInit = {}) {
  const r = await fetch(root + path, {
    ...options, headers: { 'X-Jaeger-Import': '1', ...options.headers },
    cache: 'no-store', redirect: 'error',
  });
  if (!r.ok) {
    const info = await r.json().catch(() => ({}));
    throw new Error(info.error || 'Archive request failed (' + r.status + ').');
  }
  return r;
}

export function ConversationArchive() {
  const [file, setFile] = useState<File | null>(null);
  const [audit, setAudit] = useState<Audit | null>(null);
  const [batches, setBatches] = useState<Audit[]>([]);
  const [hits, setHits] = useState<Hit[]>([]);
  const [thread, setThread] = useState<Thread | null>(null);
  const [q, setQ] = useState('');
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState<Message | null>(null);
  const [label, setLabel] = useState('');
  const [fact, setFact] = useState('');
  const [category, setCategory] = useState('personal_context');

  async function search(query: string) {
    const response = await request('/search?q=' + encodeURIComponent(query));
    setHits((await response.json()).results);
  }

  async function refresh() {
    const response = await request('/batches');
    setBatches((await response.json()).batches);
    await search(q);
  }

  useEffect(() => { void refresh().catch(e => setError(e.message)); }, []);

  async function run(action: () => Promise<void>) {
    setBusy(true); setError(''); setStatus('');
    try { await action(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  function upload(importing: boolean) {
    if (!file || (importing && !audit)) return;
    void run(async () => {
      if (!importing) setAudit(null);
      const response = await request(importing ? '/import' : '/preview', {
        method: 'POST', body: file, headers: {
          'Content-Type': 'application/zip',
          ...(importing ? { 'X-Jaeger-Export-SHA256': audit!.sha256 } : {}),
        },
      });
      const next: Audit = await response.json();
      if (importing) {
        setAudit(null);
        await refresh();
        setStatus(next.batch ? `Imported ${next.added} new and ${next.revised} revised conversations.` : 'No changes to import.');
      } else {
        setAudit(next);
        setStatus('ZIP integrity verified. Nothing has been imported.');
      }
    });
  }

  function open(id: number, after?: number) {
    void run(async () => {
      const response = await request('/thread/' + id + (after ? '?after=' + after : ''));
      const page: Thread = await response.json();
      setThread(current => after && current?.id === id ? { ...page, messages: [...current.messages, ...page.messages] } : page);
    });
  }

  function download(item: Attachment) {
    void run(async () => {
      const response = await request('/attachment/' + item.id);
      const href = URL.createObjectURL(await response.blob());
      const anchor = document.createElement('a');
      anchor.href = href; anchor.download = item.name; anchor.click();
      setTimeout(() => URL.revokeObjectURL(href), 30_000);
    });
  }

  return <div className="nx-conversation-archive">
    <h2>Import &amp; Sync</h2>
    <p>Audit and reconcile ChatGPT exports, Codex rollout ZIPs, or ZIPs from Jaeger’s local AI history collector. Imported chats stay separate from live chats and memory unless you confirm a fact.</p>
    <section aria-label="Conversation archive import">
      <label>Conversation archive ZIP <input aria-label="Conversation archive ZIP" type="file" accept=".zip,application/zip" disabled={busy} onChange={e => {
        setAudit(null); setStatus(''); setError(''); setFile(e.target.files?.[0] ?? null);
      }} /></label>
      <div className="nx-archive-actions">
        <button type="button" disabled={!file || busy} onClick={() => upload(false)}>Audit export</button>
        {audit && <button type="button" disabled={busy} onClick={() => upload(true)}>Import verified export</button>}
      </div>
      {busy && <p role="status">Working locally…</p>}
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}
      {audit && <>
        <p>{count(audit.conversations, 'conversation')} · {count(audit.messages, 'message')} · {count(audit.branch_points, 'branch point')} · {audit.archived} archived</p>
        <p>{audit.earliest || audit.latest ? `${date(audit.earliest)} – ${date(audit.latest)}` : 'No timestamps found'}</p>
        <p>{audit.added} new · {audit.revised} revised · {audit.unchanged} unchanged · {audit.older} older versions skipped</p>
        <p>{audit.attachments_available} attachments available · {audit.attachments_unavailable} unavailable</p>
        <p>{audit.zip_entries.toLocaleString()} {audit.zip_entries === 1 ? 'entry' : 'entries'} in the ZIP. These file-name matches don’t confirm what account data was exported{Object.entries(audit.extras_inventory).map(([k, n]) => ' · ' + k.replaceAll('_', ' ') + ' ' + n)}.</p>
      </>}
      {batches.length > 0 && <div className="nx-archive-actions">
        <span>{batches.length === 20 ? '20 latest imports' : count(batches.length, 'import')}</span>
        <button type="button" disabled={busy} onClick={() => {
          if (!window.confirm('Remove the latest import batch and restore previous archived revisions?')) return;
          void run(async () => {
            await request('/batches/' + batches[0].batch, { method: 'DELETE' });
            setThread(null); setReview(null); setAudit(null); await refresh(); setStatus('Latest import rolled back.');
          });
        }}>Roll back latest import</button>
      </div>}
    </section>
    <section aria-label="Search imported conversations">
      <h3>Imported conversations</h3>
      <form className="nx-archive-actions" onSubmit={e => { e.preventDefault(); void run(() => search(q)); }}>
        <input aria-label="Search imported conversations" placeholder="Search imported messages" value={q} onChange={e => setQ(e.target.value)} />
        <button disabled={busy}>Search</button>
      </form>
      {hits.length === 0 && <p>No matching imported conversations.</p>}
      <ul>{hits.map(hit => <li key={hit.message ?? 'thread-' + hit.revision}>
        <button type="button" disabled={busy} onClick={() => open(hit.revision)}>{hit.title}</button>{' '}
        <span>{hit.provider}</span>
        {hit.excerpt && <small>{hit.excerpt}</small>}
      </li>)}</ul>
      {thread && <article>
        <h3>{thread.title}</h3>
        <label>Revision <select disabled={busy} value={thread.id} onChange={e => open(Number(e.target.value))}>
          {thread.revisions.map(r => <option key={r.id} value={r.id}>{date(r.updated)} · #{r.id}</option>)}
        </select></label>
        {thread.messages.map(m => <div className="nx-archive-message" key={m.id}>
          <strong>{m.role}{m.active ? '' : ' · alternate branch'}</strong>
          <p>{m.text || 'No text in this message.'}</p>
          {m.role === 'user' && m.text && <button type="button" disabled={busy} onClick={() => {
            setReview(m); setLabel(''); setFact('');
          }}>Review for memory</button>}
        </div>)}
        {thread.next_after && <button type="button" disabled={busy} onClick={() => open(thread.id, thread.next_after!)}>Load more messages</button>}
        {thread.attachments.map(a => <button type="button" disabled={busy} key={a.id} onClick={() => download(a)}>Download {a.name}</button>)}
      </article>}
      {review && <form onSubmit={e => {
        e.preventDefault();
        void run(async () => {
          await request('/memory/' + review.id, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ label, value: fact, category, confirmed: true }),
          });
          setReview(null); setStatus('Saved your confirmed fact to Jaeger’s memory.');
        });
      }}>
        <h3>Review a fact for memory</h3>
        <blockquote>{review.text.slice(0, 2000)}</blockquote>
        <p>Write a current fact in your own words. This saves a separate memory entry that rolling back the archive does not remove.</p>
        <div className="nx-archive-actions">
          <input aria-label="Fact label" placeholder="Label" value={label} maxLength={80} required onChange={e => setLabel(e.target.value)} />
          <select aria-label="Fact category" value={category} onChange={e => setCategory(e.target.value)}>
            <option value="personal_context">Personal context</option><option value="preference">Preference</option>
            <option value="project_decision">Project decision</option><option value="goal">Goal</option>
          </select>
        </div>
        <textarea aria-label="Confirmed fact" placeholder="Write the fact to remember" value={fact} maxLength={2000} required onChange={e => setFact(e.target.value)} />
        <div className="nx-archive-actions">
          <button type="submit" disabled={busy || !label.trim() || !fact.trim()}>Confirm and remember</button>
          <button type="button" onClick={() => setReview(null)}>Cancel</button>
        </div>
      </form>}
    </section>
  </div>;
}
