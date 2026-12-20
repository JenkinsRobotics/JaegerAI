import { useEffect, useState } from 'react';
import type { Gateway } from '../gateway/index.ts';
import { approvalsLabel, emptyStatusBarFacts, statusBarConnection, statusBarText, type StatusBarFacts } from './model.ts';

const REFRESH_MS = 5000;

function effortFrom(routing: unknown): import('./model.ts').Effort | null {
  const v = (routing as { reasoning_effort?: unknown } | null)?.reasoning_effort;
  return v === 'low' || v === 'medium' || v === 'high' ? v : null;
}

/** Reads the bar's facts from the one gateway client and keeps them fresh while mounted. */
export function useStatusBar(gateway: Gateway): { connection: 'connected' | 'offline' | 'local'; message: string; facts: StatusBarFacts; pending: number; cwd:string; unread:number; metrics:Record<string,string>; account:string; refresh:()=>void; setEstop:(active:boolean,reason?:string)=>Promise<void> } {
  const [rev,reload]=useState(0),[metrics,setMetrics]=useState<Record<string,string>>({}),[account,setAccount]=useState('');
  const [cwd,setCwd]=useState(''),[unread,setUnread]=useState(0);
  const [pending, setPending] = useState(0);
  const [facts, setFacts] = useState<StatusBarFacts>(emptyStatusBarFacts);

  useEffect(() => {
    let alive = true;
    // The workspace file API is local-only. Remote clients still receive health updates.
    const local = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname);
    const fallback = (local ? gateway.workspace?.defaultCwd?.().catch(() => '') : undefined) ?? Promise.resolve('');
    let liveCwd='';
    void fallback.then(path=>{if(alive&&!liveCwd)setCwd(path);});
    const refresh = async () => {
      const [health, routing, monitor, waiting, estop] = await Promise.all([
        gateway.health().catch(() => null),
        gateway.getRouting().catch(() => null),
        gateway.systemMonitor().catch(() => null),
        gateway.pendingApprovals().catch(() => 0),
        gateway.getEstop ? gateway.getEstop().catch(() => null) : Promise.resolve(null),
      ]);
      if (!alive) return;
      setPending(waiting);setMetrics(health?.statusMetrics??{});setAccount(health?.accountName??'');
      setUnread(health?.unreadNotifications??0);
      if(health?.workspaceCwd){liveCwd=health.workspaceCwd;setCwd(liveCwd);}
      setFacts((prev) => ({
        healthy: Boolean(health?.ok),
        version: health?.version ?? '',
        uiVersion: prev.uiVersion,
        primaryModel: routing?.primary ?? '',
        routingMode: String(routing?.routing_mode ?? routing?.routingMode ?? prev.routingMode),
        effort: effortFrom(routing) ?? prev.effort,
        approvalsMode: approvalsLabel(health),
        monitor,
        estop,
      }));
    };
    void refresh();
    const timer = setInterval(() => void refresh(), REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [gateway,rev]);

  const setEstop = async (active: boolean, reason?: string) => {
    if (!gateway.setEstop) throw new Error('E-Stop control is not connected to Jaeger.');
    const next = await gateway.setEstop(active, reason);
    setFacts((prev) => ({ ...prev, estop: next }));
    reload((n) => n + 1);
  };

  return { connection: statusBarConnection(facts), message: statusBarText(facts), facts, pending, cwd, unread,metrics,account,refresh:()=>reload(n=>n+1),setEstop };
}