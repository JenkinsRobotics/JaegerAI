import { ListChecks, Pause, Play, Rocket, ShieldCheck, Zap } from 'lucide-react';
import './work.css';
import { TabBar } from './ui/TabBar.tsx';
import { useWork, type WorkProps } from './work/useWork.tsx';
import { Specialists, Workers, Objectives, Autonomy, Jobs } from './work/boardSections.tsx';
export type { Goal, SubagentsState, DecisionDigest, AutonomyBoardState } from './work/boardRecords.tsx';

export function Work(props: WorkProps) {
  const view = useWork(props);
  const {
    section, setSection, failures, loaded, jobs, autonomy,
    subagents, autoBusy, autoNotice, jobsPath, setRefresh, updateAutonomy,
    cfg, pendingJobs, runningWorkers, needsDecisionCount,
  } = view;
  return <div className="work-view">
    <div className="work-actions" style={{ display: "flex", gap: 8, padding: "10px 16px 0", justifyContent: "flex-end" }}>
      {cfg && (
        <button type="button" className="ghost" disabled={autoBusy} onClick={() => void updateAutonomy({ enabled: !cfg.enabled }, cfg.enabled ? "Autonomy paused." : "Autonomy enabled.")}>
          {cfg.enabled ? <><Pause size={13} aria-hidden="true" /> Pause Engine</> : <><Play size={13} aria-hidden="true" /> Resume Engine</>}
        </button>
      )}
      <button type="button" className="ghost" disabled={autoBusy} onClick={() => void updateAutonomy({ trigger_now: true })}>
        <Zap size={13} aria-hidden="true" /> Step Goal Now
      </button>
    </div>



    {autoNotice && <p className="work-banner" role="status">{autoNotice}</p>}
    {!loaded && <p role="status">Loading live workspace…</p>}
    {!!failures.length && <div className="work-notice" role="status">
      {failures.join(', ')} unavailable. <button className="ghost" onClick={() => setRefresh(n => n + 1)}>Refresh</button>
    </div>}

    <TabBar
      tabs={[
        { id: 'mission', label: 'Mission Control', icon: <Rocket size={14} aria-hidden="true" />, count: subagents ? runningWorkers : undefined },
        { id: 'autonomy', label: 'Autonomy & Grants', icon: <ShieldCheck size={14} aria-hidden="true" />, count: needsDecisionCount },
        { id: 'jobs', label: 'Jobs & Review', icon: <ListChecks size={14} aria-hidden="true" />, count: jobsPath ? pendingJobs.length : undefined },
      ]}
      active={section}
      onSelect={(id) => setSection(id as 'mission' | 'autonomy' | 'jobs')}
      ariaLabel="Work sections"
    />
    {section === 'mission' && <>
      <Specialists view={view} />
      <Workers view={view} />
      <Objectives view={view} />
    </>}
    {section === 'autonomy' && <Autonomy view={view} />}
    {section === 'jobs' && <Jobs view={view} />}
  </div>;
}
