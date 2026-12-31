import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { Gateway, BotDmMessage, BotExchangeRecord } from '../gateway/types';
import { ViewEmptyState, ViewErrorState, ViewLoadingState } from '../ui/ViewState.tsx';
import { filters, timeline } from './agentTimeline';

type Props = {
  gateway: Gateway;
  id: string;
  name: string;
  messages: BotDmMessage[];
  loading: boolean;
  formatTs: (at: number) => string;
};

export function AgentHistory({ gateway, id, name, messages, loading, formatTs }: Props) {
  const [filter, setFilter] = useState<(typeof filters)[number]>('All');
  const [history, setHistory] = useState<BotExchangeRecord[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState('');
  const feed = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);

  const loadHistory = useCallback(async () => {
    if (!gateway.listAgentHistory) {
      setHistoryLoading(false);
      setHistoryError('Exchange history unavailable.');
      return;
    }
    setHistoryLoading(true);
    try {
      const result = await gateway.listAgentHistory(id);
      setHistory(Array.isArray(result) ? result : []);
      setHistoryError('');
    } catch {
      setHistoryError('Could not load teammate exchanges.');
    } finally {
      setHistoryLoading(false);
    }
  }, [gateway, id]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  const rows = timeline(id, name, messages, history, filter);

  useLayoutEffect(() => {
    if (feed.current && pinned.current) feed.current.scrollTop = feed.current.scrollHeight;
  }, [filter, rows.length, rows.at(-1)?.key]);

  return (
    <div className="jg-agents-form" aria-label="Teammate history">
      <div className="jg-agents-toolbar">
        <div className="jg-agents-chips" role="group" aria-label="Filter history">
          {filters.map((f) => (
            <button
              key={f}
              type="button"
              aria-pressed={filter === f}
              className="jg-agents-chip"
              onClick={() => {
                pinned.current = true;
                setFilter(f);
              }}
            >
              {f}
            </button>
          ))}
        </div>
        <button type="button" className="jg-agents-btn" onClick={() => void loadHistory()} disabled={historyLoading}>
          Refresh
        </button>
      </div>

      {filter !== 'Direct' && historyError ? (
        <ViewErrorState compact title="Exchange history" message={historyError} onRetry={() => void loadHistory()} />
      ) : null}

      {((loading && (filter === 'All' || filter === 'Direct')) || (historyLoading && filter !== 'Direct')) ? (
        <ViewLoadingState compact title="Loading history…" />
      ) : null}

      <div
        className="bot-team-messages"
        ref={feed}
        onScroll={({ currentTarget: e }) => {
          pinned.current = e.scrollHeight - e.clientHeight - e.scrollTop < 32;
        }}
      >
        {!rows.length && !loading && !historyLoading && (!historyError || filter === 'Direct') ? (
          <ViewEmptyState
            compact
            title="No recorded exchanges"
            description={`Direct messages and teammate-to-teammate exchanges with ${name} appear here read-only.`}
          />
        ) : null}
        {rows.map((row) => (
          <div key={row.key} className={'bot-team-msg role-' + row.role}>
            <div className="bot-team-msg-meta" style={{ flexWrap: 'wrap', overflowWrap: 'anywhere' }}>
              <strong>{row.author}</strong>
              <span>{row.tag}</span>
              {row.at > 0 ? (
                <span>
                  {new Date(row.at).toLocaleDateString()} · {formatTs(row.at)}
                </span>
              ) : null}
            </div>
            <div className="bot-team-msg-body">{row.body}</div>
          </div>
        ))}
      </div>
      <small className="jg-agents-subtitle">
        Read-only history. Use Open chat to message {name} directly.
      </small>
    </div>
  );
}
