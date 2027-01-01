import type { Dispatch, SetStateAction } from 'react';
import { Send } from 'lucide-react';
import type { AutonomyBoardState } from '../Work.tsx';

interface Props {
  boardState: AutonomyBoardState | null;
  taskId?: string; taskFilter?: string;
  onOpenTask: (id: string, label: string) => void;
  answerDrafts: Record<string, string>;
  setAnswerDrafts: Dispatch<SetStateAction<Record<string, string>>>;
  moveBoardTask: (id: string, move: string, text?: string) => Promise<void>;
}

export function BoardQueue({ boardState, taskId, taskFilter, onOpenTask, answerDrafts, setAnswerDrafts, moveBoardTask }: Props) {
  const allItems = boardState?.items ?? [];
  const shown = taskId ? allItems.filter(it => it.item_id === taskId)
    : taskFilter === 'dependencies' ? allItems.filter(it => it.needs?.length)
    : taskFilter === 'failures' ? allItems.filter(it => it.state === 'failed' || (it.attempts ?? 0) > 1)
    : allItems;
  if (taskId && !shown.length) return <p role="status">Task unavailable.</p>;
  const filtered = taskFilter === 'failures' || taskFilter === 'dependencies';
  if (filtered && !shown.length) return <p className="work-empty">
    {taskFilter === 'failures' ? 'No failed or retried tasks.' : 'No task dependencies.'}
  </p>;
  const title = (item: typeof allItems[number]) => taskId
    ? <strong>{item.title}</strong>
    : <button type="button" className="jg-work-task" onClick={() => onOpenTask(item.item_id, item.title)}>{item.title}</button>;
  const needsYou = shown.filter(it => it.state === 'needs_person');
  const openItems = shown.filter(it => it.state === 'working' || it.state === 'ready' || it.state === 'waiting');
  const settledItems = shown.filter(it => it.state === 'done' || it.state === 'failed' || it.state === 'cancelled');
  return (
    <>
      {taskId && shown[0]?.brief && <p className="work-queue-note">{shown[0].brief}</p>}
      {needsYou.map(it => (
        <article key={it.item_id} className="work-queue-row needs-you">
          <div className="work-queue-top">
            <span className="work-status" data-status="needs_person">Needs you</span>
            {title(it)}
            {it.holder ? <span className="work-pill">{it.holder}</span> : null}
          </div>
          {it.question && <p className="work-queue-note">{it.question}</p>}
          <form
            className="work-steer-bar"
            onSubmit={e => {
              e.preventDefault();
              if ((answerDrafts[it.item_id] || '').trim()) void moveBoardTask(it.item_id, 'answer', answerDrafts[it.item_id]);
            }}
          >
            <input
              aria-label={`Answer ${it.title}`}
              placeholder="Reply to unblock and resume this worker immediately…"
              value={answerDrafts[it.item_id] || ''}
              onChange={e => setAnswerDrafts(prev => ({ ...prev, [it.item_id]: e.target.value }))}
            />
            <button type="submit" className="work-mini-btn" disabled={!(answerDrafts[it.item_id] || '').trim()}>
              <Send size={11} aria-hidden="true" /> Answer &amp; Resume
            </button>
            <button type="button" className="work-mini-btn" onClick={() => void moveBoardTask(it.item_id, 'cancel')}>Cancel</button>
          </form>
        </article>
      ))}

      {openItems.length > 0 && (
        <div className="work-queue-list">
          {openItems.map(it => (
            <div key={it.item_id} className={`work-queue-row${it.state === 'working' && !it.later_at ? ' live' : ''}`}>
              <div className="work-queue-top">
                <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span>
                {title(it)}
                {it.holder || it.for_bot ? <span className="work-pill">{it.holder || it.for_bot}</span> : null}
                {(it.needs?.length ?? 0) > 0 && it.state === 'waiting' ? <span className="work-pill">waiting on {it.needs!.length}</span> : null}
                <div className="work-actions" style={{ marginInlineStart: 'auto' }}>
                  <button type="button" className="work-mini-btn" onClick={() => void moveBoardTask(it.item_id, 'done', 'Marked done by owner')}>Done</button>
                  <button type="button" className="work-mini-btn" onClick={() => void moveBoardTask(it.item_id, 'cancel')}>Stop</button>
                </div>
              </div>
              {it.needs?.map(id => {
                const dep = allItems.find(row => row.item_id === id);
                return <p key={id} className="work-queue-note" style={{overflowWrap:'anywhere'}}>
                  Depends on: {dep ? `${dep.title} · ${dep.holder || dep.for_bot || 'Unassigned'} · ${dep.human_status || dep.state}` : id}
                </p>;
              })}
              {it.later_note && <p className="work-queue-note">Check-back note: {it.later_note}</p>}
            </div>
          ))}
        </div>
      )}

      {!taskId && !filtered && openItems.length === 0 && needsYou.length === 0 && (
        <p className="work-empty" style={{ margin: '4px 0 6px' }}>
          Queue is clear. Add a task above or tell Jaeger in chat to split a project across specialists.
        </p>
      )}

      {settledItems.length > 0 && (
        <details open={taskId || filtered ? true : undefined} className="work-subblock" style={{ marginTop: 8 }}>
          <summary>Settled tasks ({settledItems.length})</summary>
          <div className="work-queue-list" style={{ marginTop: 6 }}>
            {settledItems.slice(0, 12).map(it => (
              <div key={it.item_id} className="work-queue-row">
                <div className="work-queue-top">
                  <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span>
                  {title(it)}
                  <button type="button" className="work-mini-btn" style={{ marginInlineStart: 'auto' }} onClick={() => void moveBoardTask(it.item_id, 'reopen')}>Reopen</button>
                </div>
                {it.result && <p className="work-queue-note">{it.result.slice(0, 260)}</p>}
              </div>
            ))}
          </div>
        </details>
      )}
    </>
  );
}
