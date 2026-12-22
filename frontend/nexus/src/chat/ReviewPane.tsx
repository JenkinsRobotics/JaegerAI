// P2-6: Diff / Turn Review Pane — inspect changed files and unified diffs for the active
// session (or a checkpoint), filter files, search within diffs, attach inline line comments,
// and send all draft comments to the agent as one structured follow-up message.
import { useEffect, useMemo, useState } from 'react';
import { Check, Columns2, FileDiff, MessageSquarePlus, RefreshCw, RotateCcw, Send, X } from 'lucide-react';
import type { SessionDiffInfo } from '../gateway/index.ts';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import {
  filterReviewFiles,
  findInDiffLines,
  formatReviewCommentsPrompt,
  parseUnifiedDiff,
  statusBadgeLabel,
  summarizeReviewDiff,
  type ReviewCommentSide,
  type ReviewFileDiff,
  type ReviewLineComment,
} from './review-pane-model.ts';
import './review-pane.css';

type DraftTarget = {
  path: string;
  line: number;
  side: ReviewCommentSide;
  editingId?: string;
};

export function ReviewPane({
  state,
  controller,
  onClose,
  onOpenRewind,
  onSendComments,
}: {
  state: ChatState;
  controller: ChatController;
  onClose: () => void;
  onOpenRewind?: () => void;
  onSendComments: (prompt: string) => Promise<void> | void;
}) {
  const sessionId = state.sessionId;
  const [diff, setDiff] = useState<SessionDiffInfo | null>(null);
  const [checkpointId, setCheckpointId] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [fileFilter, setFileFilter] = useState('');
  const [findQuery, setFindQuery] = useState('');
  const [selectedPath, setSelectedPath] = useState<string>('');
  const [expandedLarge, setExpandedLarge] = useState<Record<string, boolean>>({});
  const [comments, setComments] = useState<ReviewLineComment[]>([]);
  const [draftTarget, setDraftTarget] = useState<DraftTarget | null>(null);
  const [draftText, setDraftText] = useState('');
  const [sending, setSending] = useState(false);
  const [splitView, setSplitView] = useState(false);
  const [hunkDecisions, setHunkDecisions] = useState<Record<string, 'accepted' | 'rejected'>>({});

  const loadDiff = async (sid: string, cp?: string) => {
    setLoading(true);
    setError('');
    try {
      const info = await controller.getSessionDiff(sid, cp || undefined);
      setDiff(info);
      if (!info) setError('Session diff is unavailable on this gateway.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load session diff.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!sessionId) {
      setDiff(null);
      setLoading(false);
      return;
    }
    void loadDiff(sessionId, checkpointId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller, sessionId, checkpointId]);

  const files = useMemo(
    () => parseUnifiedDiff(diff?.unifiedDiff || diff?.shadowDiff || '', diff?.changedFiles || []),
    [diff],
  );
  const summary = useMemo(() => summarizeReviewDiff(files), [files]);
  const visibleFiles = useMemo(() => filterReviewFiles(files, fileFilter), [files, fileFilter]);

  useEffect(() => {
    if (visibleFiles.length === 0) {
      setSelectedPath('');
      return;
    }
    if (!visibleFiles.some((f) => f.path === selectedPath)) {
      setSelectedPath(visibleFiles[0].path);
    }
  }, [visibleFiles, selectedPath]);

  const activeFile: ReviewFileDiff | null = useMemo(
    () => visibleFiles.find((f) => f.path === selectedPath) ?? visibleFiles[0] ?? null,
    [visibleFiles, selectedPath],
  );

  const findMatches = useMemo(() => findInDiffLines(activeFile, findQuery), [activeFile, findQuery]);
  const matchKeys = useMemo(
    () => new Set(findMatches.map((m) => m.hunkId + ':' + m.lineIndex)),
    [findMatches],
  );

  const commentCountsByPath = useMemo(() => {
    const map = new Map<string, number>();
    for (const c of comments) {
      map.set(c.path, (map.get(c.path) ?? 0) + 1);
    }
    return map;
  }, [comments]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        if (draftTarget) {
          setDraftTarget(null);
          setDraftText('');
        } else {
          onClose();
        }
        return;
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if ((e.key === 'j' || e.key === 'k') && visibleFiles.length > 1) {
        e.preventDefault();
        const idx = visibleFiles.findIndex((f) => f.path === activeFile?.path);
        const nextIdx = e.key === 'j'
          ? (idx + 1) % visibleFiles.length
          : (idx - 1 + visibleFiles.length) % visibleFiles.length;
        setSelectedPath(visibleFiles[nextIdx].path);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [activeFile?.path, draftTarget, onClose, visibleFiles]);

  if (!sessionId) return null;

  const checkpointLabel = diff?.checkpoints.find((c) => c.checkpointId === checkpointId)?.label;

  function openNewComment(path: string, line: number, side: ReviewCommentSide) {
    setDraftTarget({ path, line, side });
    setDraftText('');
  }

  function openEditComment(comment: ReviewLineComment) {
    setDraftTarget({ path: comment.path, line: comment.line, side: comment.side, editingId: comment.id });
    setDraftText(comment.body);
  }

  function saveDraftComment() {
    if (!draftTarget) return;
    const body = draftText.trim();
    if (!body) return;
    if (draftTarget.editingId) {
      setComments((prev) =>
        prev.map((c) => (c.id === draftTarget.editingId ? { ...c, body } : c)),
      );
    } else {
      const next: ReviewLineComment = {
        id: 'rc-' + Date.now() + '-' + Math.random().toString(36).slice(2, 7),
        path: draftTarget.path,
        line: draftTarget.line,
        side: draftTarget.side,
        body,
        createdAt: Date.now(),
      };
      setComments((prev) => [...prev, next]);
    }
    setDraftTarget(null);
    setDraftText('');
  }

  function dismissComment(id: string) {
    setComments((prev) => prev.filter((c) => c.id !== id));
  }

  const rejectedHunks = useMemo(
    () => Object.entries(hunkDecisions).filter(([, v]) => v === 'rejected').map(([k]) => k),
    [hunkDecisions],
  );

  async function handleSendComments() {
    if ((comments.length === 0 && rejectedHunks.length === 0) || sending || state.pending) return;
    const parts: string[] = [];
    const commentPrompt = comments.length > 0 ? formatReviewCommentsPrompt(comments, { checkpointLabel }) : '';
    if (commentPrompt) parts.push(commentPrompt);
    if (rejectedHunks.length > 0) {
      parts.push(
        'Please revert or revise these rejected diff hunks:\n' +
        rejectedHunks.map((k) => `- ${k}`).join('\n'),
      );
    }
    const prompt = parts.join('\n\n');
    if (!prompt) return;
    setSending(true);
    try {
      await onSendComments(prompt);
      setComments([]);
      setHunkDecisions({});
      onClose();
    } finally {
      setSending(false);
    }
  }

  return (
    <div
      className="nx-review-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="nx-review-pane" role="dialog" aria-modal="true" aria-label="Diff review">
        <header className="nx-review-head">
          <div className="nx-review-title-group">
            <FileDiff size={16} aria-hidden="true" />
            <h2 className="nx-review-title">Diff review</h2>
            <span className="nx-review-summary">
              <span>{summary.fileCount} {summary.fileCount === 1 ? 'file' : 'files'}</span>
              <span className="nx-review-stat-add">+{summary.added}</span>
              <span className="nx-review-stat-del">−{summary.removed}</span>
            </span>
          </div>
          <div className="nx-review-controls">
            {diff && diff.checkpoints.length > 0 && (
              <select
                className="nx-review-select"
                aria-label="Diff checkpoint"
                value={checkpointId}
                onChange={(e) => setCheckpointId(e.target.value)}
              >
                <option value="">Latest changes</option>
                {diff.checkpoints.map((cp) => (
                  <option key={cp.checkpointId} value={cp.checkpointId}>
                    {cp.label || cp.checkpointId}
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              className="nx-review-btn"
              disabled={loading}
              onClick={() => void loadDiff(sessionId, checkpointId)}
              title="Refresh diff"
            >
              <RefreshCw size={13} aria-hidden="true" /> Refresh
            </button>
            {onOpenRewind && (
              <button
                type="button"
                className="nx-review-btn"
                disabled={!!state.pending}
                onClick={() => { onClose(); onOpenRewind(); }}
              >
                <RotateCcw size={13} aria-hidden="true" /> Rewind…
              </button>
            )}
            <button type="button" className="nx-review-btn" onClick={onClose} aria-label="Close diff review">
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        </header>

        <div className="nx-review-body">
          <aside className="nx-review-tree" aria-label="Changed files">
            <div className="nx-review-tree-search">
              <input
                type="search"
                className="nx-review-input"
                placeholder="Filter files…"
                aria-label="Filter changed files"
                value={fileFilter}
                onChange={(e) => setFileFilter(e.target.value)}
              />
            </div>
            <ul className="nx-review-file-list">
              {visibleFiles.map((f) => {
                const count = commentCountsByPath.get(f.path) ?? 0;
                return (
                  <li key={f.path}>
                    <button
                      type="button"
                      className="nx-review-file-btn"
                      aria-current={activeFile?.path === f.path ? 'true' : undefined}
                      onClick={() => setSelectedPath(f.path)}
                      title={f.path}
                    >
                      <span className="nx-review-badge" data-status={f.status}>{statusBadgeLabel(f.status)}</span>
                      <span className="nx-review-file-path">{f.path}</span>
                      {count > 0 && <span className="nx-review-comment-pill" title={count + ' draft comment(s)'}>{count}</span>}
                      <span className="nx-review-file-counts">
                        {f.added > 0 && <span className="nx-review-stat-add">+{f.added}</span>}
                        {f.removed > 0 && <span className="nx-review-stat-del">−{f.removed}</span>}
                      </span>
                    </button>
                  </li>
                );
              })}
              {!loading && visibleFiles.length === 0 && (
                <li className="nx-review-empty">
                  {files.length === 0 ? 'No file changes recorded for this session.' : 'No files match filter.'}
                </li>
              )}
            </ul>
          </aside>

          <section className="nx-review-diff-col" aria-label="File diff">
            {activeFile && (
              <div className="nx-review-file-head">
                <span className="nx-review-file-title">
                  {activeFile.oldPath ? activeFile.oldPath + ' → ' + activeFile.path : activeFile.path}
                </span>
                <div className="nx-review-find">
                  <button
                    type="button"
                    className="nx-review-btn"
                    aria-pressed={splitView}
                    onClick={() => setSplitView((v) => !v)}
                    title="Toggle side-by-side diff view"
                  >
                    <Columns2 size={13} aria-hidden="true" /> {splitView ? 'Split' : 'Unified'}
                  </button>
                  <input
                    type="search"
                    className="nx-review-input"
                    placeholder="Find in diff…"
                    aria-label="Find in diff"
                    value={findQuery}
                    onChange={(e) => setFindQuery(e.target.value)}
                  />
                  {findQuery.trim() && (
                    <span className="nx-review-find-count">
                      {findMatches.length} {findMatches.length === 1 ? 'match' : 'matches'}
                    </span>
                  )}
                </div>
              </div>
            )}

            <div className="nx-review-diff-scroll">
              {loading && <div className="nx-review-empty">Loading session diff…</div>}
              {!loading && error && <div className="nx-review-empty" role="alert">{error}</div>}
              {!loading && !error && !activeFile && (
                <div className="nx-review-empty">No changed files to review yet.</div>
              )}
              {!loading && !error && activeFile && activeFile.noInlineDiff && activeFile.hunks.length === 0 && (
                <div className="nx-review-empty">
                  No inline text diff available for <code>{activeFile.path}</code> (binary, untracked, or empty diff).
                </div>
              )}
              {!loading && !error && activeFile && activeFile.tooLarge && !expandedLarge[activeFile.path] && (
                <div className="nx-review-empty">
                  <p>Diff too large to preview inline ({activeFile.totalLines} lines).</p>
                  <button
                    type="button"
                    className="nx-review-btn"
                    onClick={() => setExpandedLarge((prev) => ({ ...prev, [activeFile.path]: true }))}
                  >
                    Show diff anyway
                  </button>
                </div>
              )}
              {!loading && !error && activeFile && (!activeFile.tooLarge || expandedLarge[activeFile.path]) && activeFile.hunks.map((hunk) => {
                const hunkKey = `${activeFile.path} (${hunk.header})`;
                const decision = hunkDecisions[hunkKey];
                return (
                <div className="nx-review-hunk" key={hunk.id} data-decision={decision || undefined} data-split={splitView || undefined}>
                  <div className="nx-review-hunk-head">
                    <span>{hunk.header}</span>
                    <div className="nx-review-hunk-actions">
                      <button
                        type="button"
                        className="nx-review-btn"
                        aria-pressed={decision === 'accepted'}
                        onClick={() => setHunkDecisions((prev) => {
                          const next = { ...prev };
                          if (next[hunkKey] === 'accepted') delete next[hunkKey]; else next[hunkKey] = 'accepted';
                          return next;
                        })}
                      >
                        <Check size={12} aria-hidden="true" /> {decision === 'accepted' ? 'Accepted' : 'Accept'}
                      </button>
                      <button
                        type="button"
                        className="nx-review-btn"
                        aria-pressed={decision === 'rejected'}
                        onClick={() => setHunkDecisions((prev) => {
                          const next = { ...prev };
                          if (next[hunkKey] === 'rejected') delete next[hunkKey]; else next[hunkKey] = 'rejected';
                          return next;
                        })}
                      >
                        <X size={12} aria-hidden="true" /> {decision === 'rejected' ? 'Rejected' : 'Reject'}
                      </button>
                    </div>
                  </div>
                  <table className="nx-review-table">
                    <tbody>
                      {hunk.lines.map((line, idx) => {
                        const side: ReviewCommentSide = line.kind === 'del' ? 'old' : 'new';
                        const lineNum = side === 'old' ? line.oldLine : line.newLine;
                        const isMatch = matchKeys.has(hunk.id + ':' + idx);
                        const lineComments = lineNum !== null
                          ? comments.filter((c) => c.path === activeFile.path && c.line === lineNum && c.side === side)
                          : [];
                        const isDraftHere =
                          draftTarget !== null &&
                          draftTarget.path === activeFile.path &&
                          draftTarget.line === lineNum &&
                          draftTarget.side === side;
                        const sign = line.kind === 'add' ? '+' : line.kind === 'del' ? '−' : ' ';

                        return (
                          <tr key={hunk.id + '-' + idx} className="nx-review-line" data-kind={line.kind} data-match={isMatch || undefined}>
                            <td className="nx-review-ln">{line.oldLine ?? ''}</td>
                            <td className="nx-review-ln">{line.newLine ?? ''}</td>
                            <td className="nx-review-gutter">
                              {lineNum !== null && (
                                <button
                                  type="button"
                                  className="nx-review-add-comment"
                                  title={'Comment on line ' + lineNum}
                                  aria-label={'Add comment on ' + activeFile.path + ' line ' + lineNum}
                                  onClick={() => openNewComment(activeFile.path, lineNum, side)}
                                >
                                  +
                                </button>
                              )}
                            </td>
                            <td className="nx-review-code">
                              {sign} {line.text}
                              {lineComments.map((c) => (
                                <div key={c.id} className="nx-review-comment-item">
                                  <div>
                                    <strong>{c.side === 'old' ? 'Old L' + c.line : 'L' + c.line}:</strong> {c.body}
                                  </div>
                                  <div className="nx-review-comment-actions">
                                    <button type="button" className="nx-review-btn" onClick={() => openEditComment(c)}>Edit</button>
                                    <button type="button" className="nx-review-btn" onClick={() => dismissComment(c.id)}>Dismiss</button>
                                  </div>
                                </div>
                              ))}
                              {isDraftHere && (
                                <div className="nx-review-comment-box">
                                  <textarea
                                    autoFocus
                                    placeholder={'Comment on ' + activeFile.path + ' (' + (side === 'old' ? 'old L' + lineNum : 'L' + lineNum) + ')…'}
                                    value={draftText}
                                    onChange={(e) => setDraftText(e.target.value)}
                                    onKeyDown={(e) => {
                                      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                                        e.preventDefault();
                                        saveDraftComment();
                                      }
                                    }}
                                  />
                                  <div className="nx-review-comment-actions">
                                    <button type="button" className="nx-review-btn nx-review-btn-primary" disabled={!draftText.trim()} onClick={saveDraftComment}>
                                      <MessageSquarePlus size={12} aria-hidden="true" /> {draftTarget.editingId ? 'Update comment' : 'Add comment'}
                                    </button>
                                    <button type="button" className="nx-review-btn" onClick={() => { setDraftTarget(null); setDraftText(''); }}>
                                      Cancel
                                    </button>
                                  </div>
                                </div>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                );
              })}
            </div>
          </section>
        </div>

        {(comments.length > 0 || rejectedHunks.length > 0) && (
          <footer className="nx-review-tray">
            <span className="nx-review-tray-label">
              {comments.length > 0 ? `${comments.length} draft ${comments.length === 1 ? 'comment' : 'comments'}` : ''}
              {comments.length > 0 && rejectedHunks.length > 0 ? ' · ' : ''}
              {rejectedHunks.length > 0 ? `${rejectedHunks.length} rejected ${rejectedHunks.length === 1 ? 'hunk' : 'hunks'}` : ''}
            </span>
            <div className="nx-review-controls">
              <button type="button" className="nx-review-btn" onClick={() => { setComments([]); setHunkDecisions({}); }}>
                Clear
              </button>
              <button
                type="button"
                className="nx-review-btn nx-review-btn-primary"
                disabled={sending || !!state.pending}
                onClick={() => void handleSendComments()}
              >
                <Send size={13} aria-hidden="true" /> {sending ? 'Sending…' : 'Send to agent'}
              </button>
            </div>
          </footer>
        )}
      </div>
    </div>
  );
}
