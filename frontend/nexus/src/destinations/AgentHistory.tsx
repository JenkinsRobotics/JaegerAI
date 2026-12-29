import React, {useEffect, useLayoutEffect, useRef, useState} from 'react';
import type {Gateway, BotDmMessage, BotExchangeRecord} from '../gateway/types';
import {ViewEmptyState, ViewErrorState, ViewLoadingState} from '../ui/ViewState.tsx';
import {filters, timeline} from './agentTimeline';

type Props = {gateway:Gateway; id:string; name:string; messages:BotDmMessage[]; loading:boolean; formatTs:(at:number)=>string};
export function AgentHistory({gateway,id,name,messages,loading,formatTs}:Props) {
  const [filter,setFilter] = useState<typeof filters[number]>('All');
  const [history,setHistory] = useState<BotExchangeRecord[]>([]);
  const [historyLoading,setHistoryLoading] = useState(true);
  const [historyError,setHistoryError] = useState('');
  const feed = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  useEffect(() => {
    let active = true;
    let timer:number;
    async function refresh() {
      if (!gateway.listAgentHistory) {
        setHistoryLoading(false);
        setHistoryError('Handoff history unavailable.');
        return;
      }
      if (!document.hidden) {
        try {
          const result = await gateway.listAgentHistory(id);
          if (!active) return;
          setHistory(result);
          setHistoryError('');
        } catch {
          if (!active) return;
          setHistoryError('Could not refresh handoffs. Retrying…');
        } finally {
          if (active) setHistoryLoading(false);
        }
      }
      timer = window.setTimeout(refresh, 8000);
    }
    void refresh();
    return () => { active = false; window.clearTimeout(timer); };
  },[gateway,id]);
  const rows = timeline(id,name,messages,history,filter);
  useLayoutEffect(() => {
    if (feed.current && pinned.current) feed.current.scrollTop = feed.current.scrollHeight;
  },[filter,rows.length,rows.at(-1)?.key]);
  return <>
    <div className="bot-team-panel-bar" role="group" aria-label="Recent messages" style={{flexWrap:'wrap'}}>
      {filters.map(f => <button key={f} type="button" aria-pressed={filter===f}
        className={filter===f?'active':''} onClick={()=>{pinned.current=true; setFilter(f);}}>{f}</button>)}
    </div>
    {filter!=='Direct' && historyError && <ViewErrorState compact title="Handoff history" message={historyError} />}
    {((loading && (filter==='All'||filter==='Direct')) || (historyLoading && filter!=='Direct')) && (
      <ViewLoadingState compact title="Loading messages…" />
    )}
    <div className="bot-team-messages" ref={feed} onScroll={({currentTarget:e})=>{
      pinned.current = e.scrollHeight - e.clientHeight - e.scrollTop < 32;
    }}>
      {!rows.length && !loading && !historyLoading && (!historyError || filter==='Direct') && (
        <ViewEmptyState compact title="No recent messages" description={`Messages and handoffs with ${name} will appear here.`} />
      )}
      {rows.map(row => <div key={row.key} className={'bot-team-msg role-'+row.role}>
        <div className="bot-team-msg-meta" style={{flexWrap:'wrap',overflowWrap:'anywhere'}}>
          <strong>{row.author}</strong><span>{row.tag}</span>
          {row.at>0 && <span>{new Date(row.at).toLocaleDateString()} · {formatTs(row.at)}</span>}
        </div>
        <div className="bot-team-msg-body">{row.body}</div>
      </div>)}
    </div>
    <small className="bot-team-meta">Messages you send here go directly to {name}.</small>
  </>;
}
