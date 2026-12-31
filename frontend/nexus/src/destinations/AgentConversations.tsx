import { useEffect, useState } from 'react';
import type { PageProps } from './shared';
import { activeSessions, isGroupSession } from '../chat/roster/roster-status.ts';

type Entry = {sessionId:string; title:string};

export function AgentConversations({gateway, go, refresh}:Pick<PageProps, 'gateway' | 'go'> & {refresh:number}) {
  const [data, setData] = useState<{primary?:Entry; groups:Entry[]} | null>();
  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const [sessions, groups, agents] = await Promise.all([
          gateway.listSessions(), gateway.navigation?.listGroups?.(), gateway.navigation?.agents().catch(() => []),
        ]);
        if (!alive) return;
        const visible = activeSessions(sessions);
        const dispatch = visible.find(s => s.isDispatcher || s.isDispatch);
        const lead = agents?.find(agent => agent.id === 'jaeger' || agent.id === 'default');
        const rooms = new Map(visible.filter(isGroupSession).map(row => [row.sessionId, row as Entry]));
        for (const group of groups ?? []) {
          if (!sessions.some(s => s.sessionId === group.sessionId && !visible.includes(s))) rooms.set(group.sessionId, group);
        }
        setData({primary:dispatch && {sessionId:dispatch.sessionId, title:lead?.name || dispatch.title},
          groups:Array.from(rooms.values())});
      } catch { if (alive) setData(null); }
    }
    void load();
    window.addEventListener('focus', load);
    return () => {alive = false; window.removeEventListener('focus', load);};
  }, [gateway,refresh]);
  if (!data) return <p role="status">{data === null ? 'Conversations unavailable.' : 'Loading conversations…'}</p>;
  const link = (item: Entry) => <button key={item.sessionId} type="button" className="jg-agents-btn"
    onClick={() => go('chat',item.sessionId)}>{item.title}</button>;
  return <section aria-label="Agent conversations" style={{display:'flex',alignItems:'center',flexWrap:'wrap',gap:10,padding:12}}>
    <strong>Primary agent</strong>{data.primary ? link(data.primary) : 'Unavailable'}
    <strong>Group chats</strong>{data.groups.length ? data.groups.map(link) : 'No active groups'}
  </section>;
}
