// Scoped approval card (Allow once / Allow for session / Allow always / Deny with optional reason)
// and inline clarification card for open server->client requests in the chat transcript.
import { useState } from 'react';
import { Check, Clock, ShieldCheck, X } from 'lucide-react';
import { Markdown } from './Markdown.tsx';
import type { RequestDecision } from '../gateway/index.ts';
import { APPROVAL_SCOPE_META, approvalChoicesFor } from './request-card-helpers.ts';
import type { OpenRequest } from './state.ts';

export function RequestCard({
  request,
  onRespond,
}: {
  request: OpenRequest;
  onRespond: (requestId: string, decision: RequestDecision, value?: string, selectedIds?: string[]) => void;
}) {
  const [answer, setAnswer] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [denyOpen, setDenyOpen] = useState(false);
  const [denyReason, setDenyReason] = useState('');
  const clarify = request.kind.toLowerCase() === 'clarify';
  const clarifyOptions = clarify && Array.isArray(request.options) ? request.options : [];
  const multiSelect = Boolean(request.multiSelect);
  const allowFreeform = request.allowFreeform !== false;
  const choices = clarify ? [] : approvalChoicesFor(request);
  const showCommand = Boolean(request.command && request.command.trim() && request.command.trim() !== (request.prompt ?? '').trim());

  const submitDeny = () => {
    const reason = denyReason.trim();
    onRespond(request.requestId, 'deny', reason || undefined);
  };

  const toggleOption = (optId: string) => {
    if (!multiSelect) {
      onRespond(request.requestId, 'answer', answer.trim() || undefined, [optId]);
      return;
    }
    setSelectedIds((prev) => (prev.includes(optId) ? prev.filter((id) => id !== optId) : [...prev, optId]));
  };

  return (
    <div
      className={`nx-chat-request nx-chat-request-${clarify ? 'clarify' : 'approval'}`}
      role="alertdialog"
      aria-label={clarify ? 'The agent asks a question' : 'The agent asks for approval'}
    >
      <div className="nx-chat-request-head">
        <span>{clarify ? 'The agent asks' : 'The agent asks for approval'}</span>
        {!clarify && request.toolName ? <span className="nx-chat-request-tool">{request.toolName}</span> : null}
      </div>
      {request.prompt ? (
        <div className="nx-chat-request-prompt">
          <Markdown text={request.prompt} className="nx-chat-markdown nx-chat-request-text" />
        </div>
      ) : null}
      {!clarify && showCommand ? (
        <pre className="nx-chat-request-cmd"><code>{request.command}</code></pre>
      ) : null}
      {clarify ? (
        <>
          {clarifyOptions.length > 0 ? (
            <div className="nx-chat-request-actions" role={multiSelect ? 'group' : 'radiogroup'} aria-label="Choices">
              {clarifyOptions.map((opt) => {
                const isSelected = selectedIds.includes(opt.id);
                return (
                  <button
                    key={opt.id}
                    type="button"
                    className={isSelected || (!multiSelect && opt.recommended) ? 'nx-chat-request-approve' : 'nx-chat-request-scope'}
                    aria-pressed={multiSelect ? isSelected : undefined}
                    title={opt.description || opt.label}
                    onClick={() => toggleOption(opt.id)}
                  >
                    {isSelected ? <Check size={14} /> : null}
                    <span>{opt.label}</span>
                    {opt.recommended ? <span className="nx-chat-request-tool">Recommended</span> : null}
                  </button>
                );
              })}
            </div>
          ) : null}
          {allowFreeform || multiSelect || clarifyOptions.length === 0 ? (
            <form
              className="nx-chat-request-form"
              onSubmit={(e) => {
                e.preventDefault();
                const cleanAnswer = answer.trim();
                if (cleanAnswer || selectedIds.length > 0) {
                  onRespond(request.requestId, 'answer', cleanAnswer || undefined, selectedIds.length > 0 ? selectedIds : undefined);
                }
              }}
            >
              {allowFreeform || clarifyOptions.length === 0 ? (
                <input
                  className="nx-chat-request-input"
                  value={answer}
                  placeholder={clarifyOptions.length > 0 ? 'Or type a custom answer…' : 'Your answer'}
                  onChange={(e) => setAnswer(e.target.value)}
                  aria-label="Your answer"
                />
              ) : null}
              <button
                type="submit"
                className="nx-chat-request-approve"
                disabled={!answer.trim() && selectedIds.length === 0}
              >
                <Check size={14} /> {multiSelect && selectedIds.length > 0 ? `Submit (${selectedIds.length})` : 'Answer'}
              </button>
            </form>
          ) : null}
        </>
      ) : (
        <>
          <div className="nx-chat-request-actions">
            {choices.includes('approve') ? (
              <button
                type="button"
                className="nx-chat-request-approve"
                title={APPROVAL_SCOPE_META.approve.hint}
                onClick={() => onRespond(request.requestId, 'approve')}
              >
                <Check size={14} /> {APPROVAL_SCOPE_META.approve.label}
              </button>
            ) : null}
            {choices.includes('allow_session') ? (
              <button
                type="button"
                className="nx-chat-request-scope"
                title={APPROVAL_SCOPE_META.allow_session.hint}
                onClick={() => onRespond(request.requestId, 'allow_session')}
              >
                <Clock size={14} /> {APPROVAL_SCOPE_META.allow_session.label}
              </button>
            ) : null}
            {choices.includes('allow_always') ? (
              <button
                type="button"
                className="nx-chat-request-scope"
                title={APPROVAL_SCOPE_META.allow_always.hint}
                onClick={() => onRespond(request.requestId, 'allow_always')}
              >
                <ShieldCheck size={14} /> {APPROVAL_SCOPE_META.allow_always.label}
              </button>
            ) : null}
            {choices.includes('deny') ? (
              <button
                type="button"
                className="nx-chat-request-deny"
                title={APPROVAL_SCOPE_META.deny.hint}
                onClick={submitDeny}
              >
                <X size={14} /> {APPROVAL_SCOPE_META.deny.label}
              </button>
            ) : null}
            {choices.includes('deny') && !denyOpen ? (
              <button
                type="button"
                className="nx-chat-request-deny-toggle"
                onClick={() => setDenyOpen(true)}
              >
                Deny with reason…
              </button>
            ) : null}
          </div>
          {choices.includes('deny') && denyOpen ? (
            <form
              className="nx-chat-request-form nx-chat-request-deny-row"
              onSubmit={(e) => {
                e.preventDefault();
                submitDeny();
              }}
            >
              <input
                className="nx-chat-request-input"
                value={denyReason}
                placeholder="Tell the agent why (optional)"
                onChange={(e) => setDenyReason(e.target.value)}
                aria-label="Reason for denying"
                autoFocus
              />
              <button type="submit" className="nx-chat-request-deny">
                <X size={14} /> Send denial
              </button>
            </form>
          ) : null}
        </>
      )}
    </div>
  );
}
