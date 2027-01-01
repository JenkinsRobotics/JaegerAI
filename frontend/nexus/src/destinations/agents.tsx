import { useEffect, useState } from 'react';
import type { PageProps } from './shared';
import type { WorkSection } from '../registry/sections.ts';
import { TeammateManager } from './agents-manage/TeammateManager.tsx';
import { WorkerHistory } from './agents-manage/WorkerHistory.tsx';
import { PromotionProposals } from './agents-manage/PromotionProposals.tsx';
import { AgentConversations } from './AgentConversations.tsx';
import './agents.css';
import './agents-manage/agents-manage.css';

export default function Page({ gateway, go, section: tab, intent }: PageProps & {
  section: WorkSection; intent: { id: string; serial: number };
}) {
  const [machineName, setMachineName] = useState('Local machine');
  const [refreshSignal, setRefreshSignal] = useState(0);

  useEffect(() => {
    let active = true;
    gateway.health?.()
      .then((info) => {
        const resolved = typeof info?.machineName === 'string' ? info.machineName.trim() : '';
        if (active && resolved) setMachineName(resolved);
      })
      .catch(() => {
        /* Keep 'Local machine' fallback when offline/unavailable. */
      });
    return () => {
      active = false;
    };
  }, [gateway]);

  return (
    <div className="jg-agents-page" data-agents-tab={tab}>
      <header className="jg-agents-header">
        <div>
          <h1>Agents</h1>
          <p className="jg-agents-subtitle">
            Manage Teammates, inspect Worker history, and review promotions · {machineName}
          </p>
        </div>
      </header>
      <div className="jg-agents-body">
        {tab === 'teammates' || tab === 'access' || tab === 'memory' ? (
          <>
            {tab === 'teammates' && <AgentConversations gateway={gateway} go={go} refresh={refreshSignal} />}
            <TeammateManager control={tab === 'teammates' ? undefined : tab} intent={intent} gateway={gateway} go={go} refreshSignal={refreshSignal} />
          </>
        ) : tab === 'history' || tab === 'workers' ? (
          <WorkerHistory running={tab === 'workers'} />
        ) : (
          <PromotionProposals onPromoted={() => setRefreshSignal((n) => n + 1)} />
        )}
      </div>
    </div>
  );
}
