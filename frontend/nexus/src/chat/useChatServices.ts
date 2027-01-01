import { useEffect, useMemo, useState } from 'react';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import type { SlashCommandSpec, SlashSkillEntry, SubagentRun, WorkPlanProposal } from '../gateway/types.ts';
import { selectActiveSubagents, sessionWorkers } from './handoffs.ts';

export function useChatServices(controller: ChatController, state: ChatState) {
  const { gateway } = controller;
  const [machineName, setMachineName] = useState<string | undefined>(undefined);
  const [idleHideHours, setIdleHideHours] = useState<number>(24);
  const [snapshot, setSnapshot] = useState<SubagentRun[]>([]);
  const workers = useMemo(() => selectActiveSubagents(snapshot), [snapshot]);
  const completedWorkers = useMemo(() => snapshot.filter(run =>
    run.finishedAt && run.parentRequest && run.originSession === state.sessionId), [snapshot, state.sessionId]);
  const [workerError, setWorkerError] = useState('');
  const activeSubagents = useMemo(() => sessionWorkers(workers, state.sessionId)
    .filter(run => run.originSession === state.sessionId), [workers, state.sessionId]);
  useEffect(() => setWorkerError(''), [state.sessionId]);
  const [slashCommands, setSlashCommands] = useState<SlashCommandSpec[]>([]);
  const [slashSkills, setSlashSkills] = useState<SlashSkillEntry[]>([]);
  const [workPlans, setWorkPlans] = useState<WorkPlanProposal[]>([]);
  const [planBusy, setPlanBusy] = useState(false);

  // Load canonical slash commands & discovered skills once when connected.
  useEffect(() => {
    if (state.connection !== 'open') return;
    let alive = true;
    if (gateway.listSlashCommands) {
      void gateway.listSlashCommands().then((items) => {
        if (alive) setSlashCommands(items);
      }).catch((err) => {
        console.warn('[nexus] Failed to load slash commands from gateway:', err);
      });
    }
    const listSkills = gateway.listSkillCommands;
    if (listSkills) {
      void listSkills().then((items) => {
        if (alive) setSlashSkills(items);
      }).catch((err) => {
        console.warn('[nexus] Failed to load skill commands from gateway:', err);
      });
    }
    return () => { alive = false; };
  }, [gateway, state.connection]);

  // Poll/refresh proposed work plans so `/plan <task>` surfaces a one-click Proceed card immediately.
  useEffect(() => {
    const listPlans = gateway.listWorkPlans;
    if (!listPlans || state.connection !== 'open') return;
    let alive = true;
    const refresh = () => {
      void listPlans().then((items) => {
        if (alive) setWorkPlans(items);
      }).catch(() => {});
    };
    refresh();
    const timer = setInterval(refresh, 6000);
    return () => { alive = false; clearInterval(timer); };
  }, [gateway, state.connection, !!state.pending, state.sessionId]);

  const proposedPlan = useMemo(() => {
    const suggested = workPlans.filter((p) => p.state === 'suggested');
    if (suggested.length === 0) return null;
    const forSession = suggested.find((p) => p.sessionId && p.sessionId === state.sessionId);
    return forSession ?? suggested.find(p => !p.sessionId) ?? null;
  }, [workPlans, state.sessionId]);

  const handleMovePlan = (planId: string, move: 'run' | 'dismiss') => {
    const moveFn = gateway.moveWorkPlan;
    if (!moveFn || planBusy) return;
    setPlanBusy(true);
    void moveFn(planId, move).then(() => {
      setWorkPlans((prev) => prev.filter((p) => p.id !== planId));
    }).catch(() => {}).finally(() => {
      setPlanBusy(false);
    });
  };

  // Fetch host machine name once when connected
  useEffect(() => {
    if (state.connection !== 'open' || machineName) return;
    let alive = true;
    void gateway.health().then((h) => {
      if (!alive) return;
      const raw = (h as { machineName?: string }).machineName;
      if (typeof raw === 'string' && raw.trim()) {
        setMachineName(raw.trim());
      }
    }).catch(() => {});
    return () => { alive = false; };
  }, [gateway, state.connection]);

  // Read idle_hide_hours from sessions settings and refresh on nexus-settings-updated
  useEffect(() => {
    const readSettings = gateway.settings?.read;
    if (!readSettings) return;
    let alive = true;
    const loadIdleHide = () => {
      void readSettings('sessions').then((res) => {
        if (!alive || !res) return;
        const val = (res as { idle_hide_hours?: unknown }).idle_hide_hours;
        if (typeof val === 'number' && Number.isFinite(val) && val >= 0) {
          setIdleHideHours(val);
        }
      }).catch(() => {});
    };
    loadIdleHide();
    const onSettingsUpdated = () => loadIdleHide();
    window.addEventListener('nexus-settings-updated', onSettingsUpdated);
    return () => {
      alive = false;
      window.removeEventListener('nexus-settings-updated', onSettingsUpdated);
    };
  }, [gateway, state.connection]);
  useEffect(() => {
    const listFn = controller.gateway.listSubagents;
    if (!listFn || state.connection !== 'open') return;
    let alive = true;
    let revision = 0;
    const poll = () => {
      const ticket = ++revision;
      void listFn().then((runs) => {
        if (alive && ticket === revision) setSnapshot(runs);
      }).catch(() => { if (alive && ticket === revision) setSnapshot([]); });
    };
    poll();
    const timer = setInterval(() => { if (!document.hidden) poll(); }, 5000);
    return () => { alive = false; clearInterval(timer); };
  }, [controller, state.connection, state.sessionId, !!state.pending]);
  const stopSubagent = (agentId: string) => {
    const run = activeSubagents.find(s => s.agentId === agentId);
    if (!gateway.messageSubagent || !run) return;
    setWorkerError('');
    void gateway.messageSubagent(agentId, '', 'abort', run).then(() => {
      setSnapshot((prev) => prev.filter((s) => s.agentId !== agentId));
    }).catch(() => setWorkerError('Stop failed. Inspect the latest worker activity and retry.'));
  };

  return { machineName, idleHideHours, workers, completedWorkers, activeSubagents, stopSubagent, workerError,
    slashCommands, slashSkills, proposedPlan, planBusy, handleMovePlan };
}
