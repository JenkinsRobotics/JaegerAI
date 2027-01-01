import { useWindowChoice } from '../ui/windowChoice.ts';
import { useEffect, useState } from 'react';
import type { PageProps } from './shared';
import { TabBar, type TabItem } from '../ui/TabBar.tsx';
import { TeammateManager } from './agents-manage/TeammateManager.tsx';
import { WorkerHistory } from './agents-manage/WorkerHistory.tsx';
import { PromotionProposals } from './agents-manage/PromotionProposals.tsx';
import { AgentConversations } from './AgentConversations.tsx';
import './agents.css';
import './agents-manage/agents-manage.css';

export type AgentsTabId = 'teammates' | 'worker-history' | 'promotions';

export const AGENTS_TABS: readonly TabItem<AgentsTabId>[] = [
  { id: 'teammates', label: 'Teammates' },
  { id: 'worker-history', label: 'Worker history' },
  { id: 'promotions', label: 'Promotions' },
];

export default function Page({ gateway, go, back }: PageProps) {
  const [tab, setTab] = useWindowChoice<AgentsTabId>('agents', AGENTS_TABS.map(t => t.id), 'teammates');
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
        <div className="jg-agents-actions">
          <button type="button" className="jg-agents-btn" onClick={() => back()}>
            ‹ Back
          </button>
          <button type="button" className="jg-agents-btn" onClick={() => go('work')}>
            Work Board →
          </button>
          <button type="button" className="jg-agents-btn" onClick={() => go('settings:agents')}>
            Settings
          </button>
        </div>
      </header>

      <TabBar
        tabs={AGENTS_TABS}
        active={tab}
        onSelect={setTab}
        ariaLabel="Agents sections"
      />

      <div className="jg-agents-body">
        {tab === 'teammates' ? (
          <>
            <AgentConversations gateway={gateway} go={go} refresh={refreshSignal} />
            <TeammateManager gateway={gateway} go={go} refreshSignal={refreshSignal} />
          </>
        ) : tab === 'worker-history' ? (
          <WorkerHistory />
        ) : (
          <PromotionProposals onPromoted={() => setRefreshSignal((n) => n + 1)} />
        )}
      </div>
    </div>
  );
}
