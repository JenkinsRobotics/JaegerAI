// Line-anchored Diff Review Panel embedded in WorkReview.
// Click or press Enter/Space on any diff line to anchor an inline comment, edit/delete comments,
// and send all comments back to the agent as structured feedback.

import { useEffect, useMemo, useRef, useState } from 'react';
import { FileDiff, MessageSquarePlus, Pencil, RefreshCw, Send, Trash2, X } from 'lucide-react';
import { fetchReviewDiff, submitReviewFeedback } from '../gateway/reviewFeedback.ts';
import { ViewEmptyState, ViewErrorState, ViewLoadingState } from '../ui/ViewState.tsx';
import {
  buildReviewFeedbackPayload,
  commentAnchorKey,
  countCommentsByFile,
  deleteReviewComment,
  parseUnifiedReviewDiff,
  upsertReviewComment,
  type AnchoredReviewComment,
  type DiffLineSide,
} from './reviewCommentsModel.ts';
import './diff-review.css';

interface DraftAnchor {
  file: string;
  line: number;
  side: DiffLineSide;
  editingId?: string;
}

export interface DiffReviewPanelProps {
  initialDiff?: string;
  initialSessionId?: string;
  onFeedbackDraft?: (prompt: string) => void;
  onOpenChat?: () => void;
}

export function DiffReviewPanel({
  initialDiff = '',
  initialSessionId = '',
  onFeedbackDraft,
  onOpenChat,
}: DiffReviewPanelProps) {
  const [sessionId, setSessionId] = useState(initialSessionId);
  const [rawDiff, setRawDiff] = useState(initialDiff);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [loading, setLoading] = useState(!initialDiff);
  const [error, setError] = useState('');
  const [unavailableHint, setUnavailableHint] = useState('');
  const [selectedFile, setSelectedFile] = useState('');
  const [comments, setComments] = useState<AnchoredReviewComment[]>([]);
  const [anchor, setAnchor] = useState<DraftAnchor | null>(null);
  const [draftBody, setDraftBody] = useState('');
  const [summary, setSummary] = useState('');
  const [sending, setSending] = useState(false);
  const [statusNotice, setStatusNotice] = useState('');
  const [hasFallback, setHasFallback] = useState(false);
  const [copyNotice, setCopyNotice] = useState('');
  const fallbackRef = useRef<HTMLTextAreaElement>(null);

  const loadDiff = async (sid?: string) => {
    setLoading(true);
    setError('');
    setUnavailableHint('');
    const result = await fetchReviewDiff(sid);
    setLoading(false);
    if (result.ok) {
      setRawDiff(result.unifiedDiff);
    } else if (result.unavailable) {
      setUnavailableHint(result.error || 'Diff endpoint unavailable.');
    } else if (result.error) {
      setError(result.error);
    }
  };

  useEffect(() => {
    if (!initialDiff) {
      void loadDiff(initialSessionId || undefined);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const previousSession = useRef(initialSessionId);
  useEffect(() => {
    if (previousSession.current === initialSessionId) return;
    const previous = previousSession.current;
    previousSession.current = initialSessionId;
    // Keep existing comments attached to their original session and diff.
    if (comments.length === 0 && sessionId === previous) {
      setSessionId(initialSessionId);
      setHasFallback(false);
      setRawDiff('');
      if (!initialDiff) void loadDiff(initialSessionId || undefined);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialSessionId]);

  const files = useMemo(() => parseUnifiedReviewDiff(rawDiff), [rawDiff]);
  const countsByFile = useMemo(() => countCommentsByFile(comments), [comments]);

  useEffect(() => {
    if (files.length === 0) {
      setSelectedFile('');
      return;
    }
    if (!files.some((f) => f.path === selectedFile)) {
      setSelectedFile(files[0].path);
    }
  }, [files, selectedFile]);

  const activeFile = useMemo(
    () => files.find((f) => f.path === selectedFile) ?? files[0] ?? null,
    [files, selectedFile],
  );

  const commentsByAnchor = useMemo(() => {
    const map = new Map<string, AnchoredReviewComment[]>();
    for (const c of comments) {
      const key = commentAnchorKey(c.file, c.line, c.side);
      const list = map.get(key) ?? [];
      list.push(c);
      map.set(key, list);
    }
    return map;
  }, [comments]);

  const openCommentBox = (file: string, line: number, side: DiffLineSide, editing?: AnchoredReviewComment) => {
    setAnchor({ file, line, side, editingId: editing?.id });
    setDraftBody(editing?.body ?? '');
  };

  const commitDraft = () => {
    if (!anchor || !draftBody.trim()) return;
    setComments((prev) =>
      upsertReviewComment(prev, {
        id: anchor.editingId,
        file: anchor.file,
        line: anchor.line,
        side: anchor.side,
        body: draftBody,
      }),
    );
    setAnchor(null);
    setDraftBody('');
    setStatusNotice('');
  };

  const handleSend = async () => {
    if (comments.length === 0 && !summary.trim()) return;
    setSending(true);
    setError('');
    setStatusNotice('');
    try {
      const payload = buildReviewFeedbackPayload(comments, summary, {
        sessionId: sessionId.trim() || undefined,
      });
      const result = await submitReviewFeedback(payload);
      setStatusNotice(result.message);
      if (result.fallbackDraft) {
        setHasFallback(true);
        setCopyNotice('');
        onFeedbackDraft?.(result.fallbackDraft);
      }
      if (result.delivered) {
        setComments([]);
        setSummary('');
        setHasFallback(false);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send review feedback.');
    } finally {
      setSending(false);
    }
  };

  const fallbackText = hasFallback && (comments.length > 0 || summary.trim())
    ? buildReviewFeedbackPayload(comments, summary).formattedPrompt
    : '';

  const copyFallback = async () => {
    try {
      await navigator.clipboard.writeText(fallbackText);
      setCopyNotice('Feedback copied.');
    } catch {
      fallbackRef.current?.focus();
      fallbackRef.current?.select();
      setCopyNotice('Select and copy the feedback text manually.');
    }
  };

  return (
    <section className="jg-diff-review" aria-label="Line-anchored code diff review">
      <div className="jg-diff-review-head">
        <div className="jg-diff-review-title">
          <FileDiff size={16} aria-hidden="true" />
          <h3>Line-anchored diff review</h3>
          <span className="jg-diff-count-badge" aria-label={comments.length + ' draft review comments'}>
            {comments.length} comment{comments.length === 1 ? '' : 's'}
          </span>
        </div>

        <div className="jg-diff-review-controls">
          <input
            type="text"
            className="jg-diff-input"
            value={sessionId}
            onChange={(e) => setSessionId(e.target.value)}
            placeholder="Session ID (optional)"
            aria-label="Session ID for diff lookup"
          />
          <button
            type="button"
            className="jg-diff-btn"
            onClick={() => void loadDiff(sessionId.trim() || undefined)}
            disabled={loading}
          >
            <RefreshCw size={13} aria-hidden="true" />
            <span>Load diff</span>
          </button>
          <button
            type="button"
            className="jg-diff-btn"
            onClick={() => setPasteOpen((open) => !open)}
            aria-expanded={pasteOpen}
          >
            <span>{pasteOpen ? 'Hide patch' : 'Paste diff'}</span>
          </button>
        </div>
      </div>

      {pasteOpen ? (
        <div className="jg-diff-paste">
          <label htmlFor="jg-diff-paste-area">Unified diff</label>
          <textarea
            id="jg-diff-paste-area"
            rows={6}
            value={rawDiff}
            onChange={(e) => setRawDiff(e.target.value)}
            placeholder="Paste a git diff (--- a/file, +++ b/file, @@ ... @@) to anchor line comments"
          />
        </div>
      ) : null}

      {statusNotice ? (
        <p className="jg-diff-notice" role="status">
          {statusNotice}
        </p>
      ) : null}

      {error ? (
        <ViewErrorState
          compact
          title="Diff review error"
          message={error}
          onRetry={() => void loadDiff(sessionId.trim() || undefined)}
        />
      ) : null}

      {loading ? (
        <ViewLoadingState title="Loading diff…" detail="Fetching changed files and hunks from the gateway." />
      ) : files.length === 0 ? (
        <ViewEmptyState
          title="No diff loaded yet"
          description={
            unavailableHint ||
            'Enter a session ID and select Load diff, or paste a unified diff to comment on specific lines.'
          }
          action={{ label: 'Paste a unified diff', onClick: () => setPasteOpen(true) }}
        />
      ) : (
        <div className="jg-diff-review-body">
          <aside className="jg-diff-file-list" aria-label="Changed files">
            {files.map((file) => {
              const count = countsByFile[file.path] ?? 0;
              const isSelected = activeFile?.path === file.path;
              return (
                <button
                  key={file.path}
                  type="button"
                  className={isSelected ? 'jg-diff-file-item is-active' : 'jg-diff-file-item'}
                  aria-current={isSelected ? 'true' : undefined}
                  onClick={() => setSelectedFile(file.path)}
                >
                  <span className="jg-diff-file-path">{file.path}</span>
                  <span className="jg-diff-file-stats">
                    <span className="jg-diff-stat-add">+{file.additions}</span>
                    <span className="jg-diff-stat-del">-{file.deletions}</span>
                    {count > 0 ? <span className="jg-diff-count-badge">{count}</span> : null}
                  </span>
                </button>
              );
            })}
          </aside>

          <div className="jg-diff-code-pane">
            {activeFile ? (
              <>
                <div className="jg-diff-code-head">
                  <span className="jg-diff-file-path">{activeFile.path}</span>
                  <span className="jg-diff-hint">Click or press Enter on any line to add a comment</span>
                </div>
                {activeFile.hunks.map((hunk) => (
                  <div key={hunk.id} className="jg-diff-hunk">
                    <div className="jg-diff-hunk-header">{hunk.header}</div>
                    {hunk.lines.map((line, idx) => {
                      const canComment = line.kind !== 'meta' && line.anchorLine !== null;
                      const side: DiffLineSide = line.kind === 'meta' ? 'context' : line.kind;
                      const lineNum = line.anchorLine ?? 0;
                      const key = canComment ? commentAnchorKey(activeFile.path, lineNum, side) : '';
                      const anchored = key ? commentsByAnchor.get(key) ?? [] : [];
                      const isComposingHere =
                        canComment &&
                        anchor !== null &&
                        anchor.file === activeFile.path &&
                        anchor.line === lineNum &&
                        anchor.side === side;

                      return (
                        <div key={hunk.id + '-' + idx} className="jg-diff-line-wrap">
                          <div
                            className={'jg-diff-line jg-diff-line--' + line.kind}
                            role={canComment ? 'button' : undefined}
                            tabIndex={canComment ? 0 : undefined}
                            aria-label={
                              canComment
                                ? 'Comment on ' + activeFile.path + ' line ' + lineNum
                                : undefined
                            }
                            onClick={() => {
                              if (canComment) openCommentBox(activeFile.path, lineNum, side);
                            }}
                            onKeyDown={(e) => {
                              if (canComment && (e.key === 'Enter' || e.key === ' ')) {
                                e.preventDefault();
                                openCommentBox(activeFile.path, lineNum, side);
                              }
                            }}
                          >
                            <span className="jg-diff-gutter">{line.oldLine ?? ''}</span>
                            <span className="jg-diff-gutter">{line.newLine ?? ''}</span>
                            <span className="jg-diff-sign" aria-hidden="true">
                              {line.kind === 'add' ? '+' : line.kind === 'del' ? '-' : ' '}
                            </span>
                            <code className="jg-diff-text">{line.text || ' '}</code>
                            {canComment ? (
                              <span className="jg-diff-add-icon" aria-hidden="true">
                                <MessageSquarePlus size={13} />
                              </span>
                            ) : null}
                          </div>

                          {anchored.map((c) => (
                            <div key={c.id} className="jg-diff-comment-card">
                              <div className="jg-diff-comment-meta">
                                <span>
                                  {c.file}:{c.line} ({c.side})
                                </span>
                                <span className="jg-diff-comment-actions">
                                  <button
                                    type="button"
                                    className="jg-diff-icon-btn"
                                    aria-label="Edit comment"
                                    onClick={() => openCommentBox(c.file, c.line, c.side, c)}
                                  >
                                    <Pencil size={12} aria-hidden="true" />
                                  </button>
                                  <button
                                    type="button"
                                    className="jg-diff-icon-btn"
                                    aria-label="Delete comment"
                                    onClick={() => setComments((prev) => deleteReviewComment(prev, c.id))}
                                  >
                                    <Trash2 size={12} aria-hidden="true" />
                                  </button>
                                </span>
                              </div>
                              <p className="jg-diff-comment-body">{c.body}</p>
                            </div>
                          ))}

                          {isComposingHere ? (
                            <div className="jg-diff-composer">
                              <textarea
                                rows={3}
                                autoFocus
                                value={draftBody}
                                onChange={(e) => setDraftBody(e.target.value)}
                                placeholder={'Comment on line ' + lineNum + '…'}
                                aria-label={'Review comment for line ' + lineNum}
                                onKeyDown={(e) => {
                                  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                                    e.preventDefault();
                                    commitDraft();
                                  } else if (e.key === 'Escape') {
                                    e.preventDefault();
                                    setAnchor(null);
                                  }
                                }}
                              />
                              <div className="jg-diff-composer-actions">
                                <button
                                  type="button"
                                  className="jg-diff-btn"
                                  onClick={() => {
                                    setAnchor(null);
                                    setDraftBody('');
                                  }}
                                >
                                  <X size={12} aria-hidden="true" />
                                  <span>Cancel</span>
                                </button>
                                <button
                                  type="button"
                                  className="jg-diff-btn jg-diff-btn--primary"
                                  disabled={!draftBody.trim()}
                                  onClick={commitDraft}
                                >
                                  <span>{anchor.editingId ? 'Update comment' : 'Add comment'}</span>
                                </button>
                              </div>
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>
                ))}
              </>
            ) : null}
          </div>
        </div>
      )}

      {fallbackText ? (
        <div className="jg-diff-paste" role="region" aria-label="Undelivered review feedback">
          <label htmlFor="jg-diff-fallback">Review feedback saved as a draft. Your comments are still here.</label>
          <textarea id="jg-diff-fallback" ref={fallbackRef} rows={6} readOnly value={fallbackText} />
          <div className="jg-diff-review-controls">
            <button type="button" className="jg-diff-btn" onClick={() => void copyFallback()}>Copy feedback</button>
            {onOpenChat ? (
              <button
                type="button"
                className="jg-diff-btn"
                onClick={() => {
                  onFeedbackDraft?.(fallbackText);
                  onOpenChat();
                }}
              >
                Open Chat
              </button>
            ) : null}
            {copyNotice ? <span role="status">{copyNotice}</span> : null}
          </div>
        </div>
      ) : null}

      <div className="jg-diff-submit-bar">
        <input
          type="text"
          className="jg-diff-input jg-diff-summary-input"
          value={summary}
          onChange={(e) => setSummary(e.target.value)}
          placeholder="Overall review summary (optional)"
          aria-label="Overall review summary"
        />
        <button
          type="button"
          className="jg-diff-btn jg-diff-btn--primary"
          disabled={sending || (comments.length === 0 && !summary.trim())}
          onClick={() => void handleSend()}
        >
          <Send size={13} aria-hidden="true" />
          <span>
            {sending
              ? 'Sending…'
              : 'Send ' + comments.length + ' comment' + (comments.length === 1 ? '' : 's') + ' to agent'}
          </span>
        </button>
      </div>
    </section>
  );
}
