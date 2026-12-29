import { AlertTriangle, CheckCircle2, ChevronsDownUp, Copy, Eye, EyeOff, GitBranch, RefreshCw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { Gateway } from '../gateway/index.ts';
import '@xterm/xterm/css/xterm.css';

type API = NonNullable<Gateway['workspace']>;
type Entry = Awaited<ReturnType<API['list']>>[number];
type DiagReport = Awaited<ReturnType<NonNullable<API['diagnostics']>>>;
type Props = { api: API; sid: string | null };

export function WorkspaceTool({ api, sid, review, reveal }: Props & { review: boolean; reveal?: { path: string } }) {
  const [ignored, showIgnored] = useState(false);
  const [cwd, setCwd] = useState('');
  const [branch, setBranch] = useState('');
  const [diag, setDiag] = useState<DiagReport | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!review) {
      void api.defaultCwd?.().then(setCwd).catch(() => setCwd(''));
      void api.defaultBranch?.().then(setBranch).catch(() => setBranch(''));
    }
  }, [api, review, sid]);

  const [trail, setTrail] = useState<Entry[]>([]);
  useEffect(() => {
    if (reveal) setTrail([{ name: reveal.path.split('/').pop() || 'Workspace', path: reveal.path, directory: true }]);
  }, [reveal]);
  const [rev, refresh] = useState(0);
  const [data, setData] = useState<Entry[] | string>('');
  const cur = trail.at(-1);
  const viewingFile = !review && !!cur && !cur.directory;

  useEffect(() => {
    let active = true;
    setData('Loading…');
    setDiag(null);
    const task = review
      ? sid ? api.diff(sid) : Promise.resolve('Select a chat to review changes.')
      : cur && !cur.directory ? api.read(cur.path) : api.list(cur?.path ?? cwd, ignored);
    task.then(
      (result) => { if (active) setData(result || (review ? 'No changes' : 'Empty file')); },
      (e) => { if (active) setData(e.status === 404 ? 'No workspace available.' : e.message); },
    );
    if (!review && cur && !cur.directory && api.diagnostics) {
      void api.diagnostics(cur.path).then((rep) => { if (active) setDiag(rep); }).catch(() => undefined);
    }
    return () => { active = false; };
  }, [api, trail, sid, review, rev, cwd, ignored, cur]);

  const diagByLine = new Map<number, string>();
  if (diag) {
    for (const d of diag.diagnostics) {
      if (!diagByLine.has(d.line)) diagByLine.set(d.line, d.severity);
    }
  }

  function copyMention() {
    if (!cur) return;
    const rel = cwd && cur.path.startsWith(cwd + '/') ? cur.path.slice(cwd.length + 1) : cur.path;
    void navigator.clipboard?.writeText(`@file:${rel}`).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }).catch(() => undefined);
  }

  return (
    <div className="nx-tool" data-files={!review || undefined}>
      {!!trail.length && (
        <div className="nx-tool-crumb">
          <button type="button" onClick={() => setTrail(trail.slice(0, -1))}>← {trail.at(-1)?.name}</button>
          {viewingFile && (
            <button type="button" className="nx-tool-mention" onClick={copyMention} title="Copy @file mention for chat">
              <Copy size={12} /> {copied ? 'Copied' : '@file'}
            </button>
          )}
        </div>
      )}
      <header className="nx-tree-actions">
        <span title={cwd}>{review ? 'Review' : cwd.split('/').pop() || 'Files'}</span>
        {!review && branch && (
          <span className="nx-tool-branch" title={`Git branch: ${branch}`}>
            <GitBranch size={11} aria-hidden="true" /> {branch}
          </span>
        )}
        {!review && (
          <button
            type="button"
            title={ignored ? 'Hide gitignored files' : 'Show gitignored files'}
            aria-label={ignored ? 'Hide gitignored files' : 'Show gitignored files'}
            aria-pressed={ignored}
            onClick={() => showIgnored(!ignored)}
          >
            {ignored ? <EyeOff size={15} /> : <Eye size={15} />}
          </button>
        )}
        <button type="button" title="Refresh" aria-label={review ? 'Refresh changes' : 'Refresh tree'} onClick={() => refresh((n) => n + 1)}>
          <RefreshCw size={15} />
        </button>
        {!review && (
          <button type="button" title="Collapse all folders" aria-label="Collapse all folders" onClick={() => setTrail([])}>
            <ChevronsDownUp size={15} />
          </button>
        )}
      </header>
      {!review && cwd && <small title={cwd}>{cwd}</small>}
      {viewingFile && diag && (
        <div className="nx-lsp-bar" data-ok={diag.ok || undefined}>
          {diag.errorCount > 0 || diag.warningCount > 0 ? (
            <>
              <AlertTriangle size={12} aria-hidden="true" />
              <span>{diag.errorCount} err · {diag.warningCount} warn ({diag.checker})</span>
            </>
          ) : (
            <>
              <CheckCircle2 size={12} aria-hidden="true" />
              <span>LSP clean ({diag.checker})</span>
            </>
          )}
        </div>
      )}
      {viewingFile && diag && diag.diagnostics.length > 0 && (
        <ul className="nx-lsp-list" aria-label="LSP diagnostics">
          {diag.diagnostics.slice(0, 8).map((d, i) => (
            <li key={i} data-sev={d.severity}>
              <code>L{d.line}:{d.col}</code> {d.message}
            </li>
          ))}
        </ul>
      )}
      {typeof data === 'string' ? (
        viewingFile ? (
          <ol className="nx-code-lines">
            {data.split('\n').map((line, i) => {
              const ln = i + 1;
              const sev = diagByLine.get(ln);
              return (
                <li key={ln} data-diag={sev || undefined}>
                  <span className="nx-code-ln">{ln}</span>
                  <code>{line || ' '}</code>
                </li>
              );
            })}
          </ol>
        ) : (
          <pre>{data}</pre>
        )
      ) : data.length ? (
        data.map((e) => (
          <button type="button" key={e.path} onClick={() => setTrail([...trail, e])}>
            {e.directory ? '▸ ' : ''}{e.name}
          </button>
        ))
      ) : (
        'Empty folder'
      )}
    </div>
  );
}

export function Shell({ api, sid }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [start, setStart] = useState(false);
  const [message, setMessage] = useState('Interactive shell in your Jaeger workspace. Closing the pane ends the shell.');
  useEffect(() => {
    if (!start || !sid) return;
    let disposed = false;
    let cleanup = () => {};
    async function connect(id: string) {
      const [{ Terminal }, { FitAddon }] = await Promise.all([import('@xterm/xterm'), import('@xterm/addon-fit')]);
      if (disposed) return;
      const cs = getComputedStyle(document.documentElement);
      const bg = cs.getPropertyValue('--jg-surface-sunken').trim() || '#0e0e0e';
      const fg = cs.getPropertyValue('--jg-text-primary').trim() || '#f5f5f5';
      const term = new Terminal({ fontSize: 12, theme: { background: bg, foreground: fg }, cursorBlink: true });
      const fit = new FitAddon();
      term.loadAddon(fit);
      term.open(host.current!);
      fit.fit();
      cleanup = () => term.dispose();
      const ws = await api.terminal(id, term.cols, term.rows);
      if (disposed) { ws.close(); return; }
      ws.binaryType = 'arraybuffer';
      const ro = new ResizeObserver(() => { if (!disposed) fit.fit(); });
      cleanup = () => { ro.disconnect(); ws.close(); term.dispose(); };
      ws.onopen = () => { if (disposed) return; ro.observe(host.current!); term.focus(); };
      ws.onmessage = (e) => { if (!disposed && e.data instanceof ArrayBuffer) term.write(new Uint8Array(e.data)); };
      ws.onclose = () => { if (!disposed) { setStart(false); setMessage('Terminal disconnected.'); } };
      term.onData((d) => { if (ws.readyState === 1) ws.send(d); });
      term.onResize(({ cols, rows }) => { if (ws.readyState === 1) ws.send(`\x1b[RESIZE:${cols};${rows}]`); });
    }
    connect(sid).catch((e) => { if (!disposed) { setMessage(e.message); setStart(false); } });
    return () => { disposed = true; cleanup(); };
  }, [api, sid, start]);
  return start ? (
    <div style={{ height: '100%', overflow: 'hidden' }} ref={host} />
  ) : (
    <div className="nx-tool">
      {sid ? <>{message}<button type="button" onClick={() => setStart(true)}>Start terminal</button></> : 'Open a chat session to start a terminal.'}
    </div>
  );
}
