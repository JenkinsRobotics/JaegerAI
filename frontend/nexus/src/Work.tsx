import { Pause, Play, Zap } from 'lucide-react';
import './work.css';
import { BoardQueue } from './work/BoardQueue.tsx';
import { useWork, type WorkProps } from './work/useWork.tsx';
import { Specialists, Workers, Objectives, Autonomy, Jobs } from './work/boardSections.tsx';
export type { Goal, SubagentsState, DecisionDigest, AutonomyBoardState } from './work/boardRecords.tsx';

export function Work(props: WorkProps) {
  const view = useWork(props);
  const {
    section, failures, loaded, autoBusy, autoNotice, setRefresh, updateAutonomy, cfg, advanced,
    boardState, answerDrafts, setAnswerDrafts, moveBoardTask,
  } = view;
  const {taskId, taskFilter, onOpenTask} = props;
  const queue = <BoardQueue {...{boardState, taskFilter, taskId, onOpenTask,
    answerDrafts, setAnswerDrafts, moveBoardTask}} />;
  if (taskId || taskFilter === 'dependencies' || taskFilter === 'failures') {
    return <div className="work-view">
      {autoNotice && <p className="work-banner" role="status">{autoNotice}</p>}
      {failures.length ? <p role="alert">Unable to refresh task.</p>
        : loaded ? queue : <p role="status">Loading task…</p>}
    </div>;
  }
  return <div className="work-view">
    {advanced && <div className="work-actions work-board-toolbar">
      {cfg && (
        <button type="button" className="ghost" disabled={autoBusy} onClick={() => void updateAutonomy({ enabled: !cfg.enabled }, cfg.enabled ? "Autonomy paused." : "Autonomy enabled.")}>
          {cfg.enabled ? <><Pause size={13} aria-hidden="true" /> Pause Engine</> : <><Play size={13} aria-hidden="true" /> Resume Engine</>}
        </button>
      )}
      <button type="button" className="ghost" disabled={autoBusy} onClick={() => void updateAutonomy({ trigger_now: true })}>
        <Zap size={13} aria-hidden="true" /> Step Goal Now
      </button>
    </div>}



    {autoNotice && <p className="work-banner" role="status">{autoNotice}</p>}
    {!loaded && <p role="status">Loading live workspace…</p>}
    {!!failures.length && <div className="work-notice" role="status">
      {failures.join(', ')} unavailable. <button className="ghost" onClick={() => setRefresh(n => n + 1)}>Refresh</button>
    </div>}

    {section === 'mission' && <>
      <Specialists view={view} focusTask={props.focusTask}>{queue}</Specialists>
      {advanced && <><Workers view={view} /><Objectives view={view} /></>}
    </>}
    {section === 'autonomy' && <Autonomy view={view} />}
    {section === 'jobs' && <Jobs view={view} />}
  </div>;
}
