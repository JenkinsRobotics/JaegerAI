import { useEffect, useState } from 'react';
import { readToolScope } from '../gateway/liveWork.ts';
import type { WorkRun } from '../work/liveWorkContract.ts';

export function Portrait({alpha,active}:{alpha:boolean;active:boolean}) {
  return <svg aria-hidden="true" width="30" height="30" viewBox="0 0 40 40" className="cc-face" data-active={active} fill="currentColor">
    <circle cx="20" cy="20" r="19" opacity=".12"/>
    <path d={alpha?'M4 33L7 13Q20 -6 33 13L36 33L27 29L20 35L13 29Z':'M7 11L14 6H26L33 11V26L24 34H16L7 26Z'} opacity=".25"/>
    <path d={alpha?'M6 29Q5 5 20 6T34 29L28 17L24 12L11 21Z':'M8 15V11L14 7H26L32 11V15L22 18H18ZM10 24L17 28H23L30 24L24 33H16Z'}/>
    <path d={alpha?'M12 23L17 22M23 22L28 23':'M12 20L17 21M23 21L28 20'} className="cc-eyes" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round"/>
    <circle className="cc-orbit" cx="20" cy="20" r="19" stroke="currentColor" fill="none" strokeDasharray="30 30"/>
  </svg>;
}

export function SessionAccess({run}:{run:WorkRun}) {
  const sid=run.kind==='turn' ? run.session_id : '';
  const [scope,setScope]=useState('Checking…');
  useEffect(()=>{
    if(!sid) return;
    const controller=new AbortController();
    let timer:number;
    async function sync(){
      const value=await readToolScope(sid,AbortSignal.any([controller.signal,AbortSignal.timeout(6000)])).catch(()=>'Unknown');
      if(controller.signal.aborted) return;
      setScope(value);
      timer=window.setTimeout(sync,15000);
    }
    void sync();
    return ()=>{controller.abort();window.clearTimeout(timer);};
  },[sid]);
  return <small title="Session tool permissions only. Machine access and individual approvals are separate.">Session · {sid ? scope : 'Unknown'}</small>;
}
