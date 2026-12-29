import { classifySessionRunBucket } from './rail-helpers.ts';

export function sessionPulse(rows: {sessionId:string; status?:string}[],
  activity: Parameters<typeof classifySessionRunBucket>[1], online:boolean, active=false) {
  if (!online) return { tone:'offline', label:'Offline' };
  let running=0, waiting=0;
  for (const row of new Map(rows.map(s=>[s.sessionId,s])).values()) {
    const state=classifySessionRunBucket(row,activity);
    if (state==='running') running++;
    if (state==='needs_input') waiting++;
  }
  const label=[waiting && `${waiting} Needs attention`, running && `${running} Running`].filter(Boolean).join(' · ');
  return { tone:waiting?'attention':running||active?'working':'idle', label:label||(active?'Working':'Idle') };
}
