import React, {useState} from 'react';
import type {Gateway, ProfileChange, WorkProfile} from '../gateway/types';

type Request = NonNullable<Gateway['workProfiles']>;

export function WorkProfiles({request}: {request:Request}) {
  const [rows,setRows] = useState<WorkProfile[]>();
  const [id,select] = useState('research');
  const [draft,edit] = useState<{name:string;instructions:string;source?:WorkProfile}>();
  const [confirm,setConfirm] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [notice,setNotice] = useState('');
  const current = rows?.find(p=>p.id===id);
  const prompt = `Use a temporary worker with profile_id=${id} for this task: `;

  async function load(change?:ProfileChange) {
    setBusy(true); setError(''); setNotice('');
    try {
      const data = await request(change);
      setRows(data.profiles);
      select(change && change.action!=='delete' && data.changed ? data.changed : data.profiles[0]?.id || '');
      setNotice(change ? change.action==='delete' ? 'Profile deleted.' : 'Profile saved.' : '');
      edit(undefined); setConfirm(false);
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not load profiles.'); }
    finally { setBusy(false); }
  }

  function save(e:React.FormEvent) {
    e.preventDefault();
    if (!draft || busy) return;
    const {source,name,instructions} = draft;
    void load(source ? {action:'edit',id:source.id,version:source.version,name,instructions} : {action:'create',name,instructions});
  }

  return <details className="work-profiles" onToggle={e=>{if(e.currentTarget.open && !rows && !busy) void load()}}>
    <summary>Agent Profiles · Optional</summary>
    <p>Give a temporary assistant a way to work. Profiles don’t create permanent agents or grant access.</p>
    {busy && <p role="status">{rows?'Saving…':'Loading profiles…'}</p>}
    {error && <p role="alert">{error} <button disabled={busy} onClick={()=>void load()}>Reload saved profiles{draft?' and discard draft':''}</button></p>}
    {notice && <p role="status">{notice}</p>}
    {draft ? <form className="bot-team-form" onSubmit={save}>
      <label>Profile title<input required autoFocus maxLength={64} disabled={busy} value={draft.name} onChange={e=>edit({...draft,name:e.target.value})}/></label>
      <label>Working instructions<textarea required rows={5} maxLength={3000} disabled={busy} value={draft.instructions} onChange={e=>edit({...draft,instructions:e.target.value})}/></label>
      <p>Describe the method and expected result. Don’t include passwords or private account details.</p>
      <div className="subagent-filters"><button disabled={busy || !draft.name.trim() || !draft.instructions.trim()}>Save profile</button>
        <button disabled={busy} type="button" onClick={()=>{edit(undefined);setError('')}}>Cancel</button></div>
    </form> : rows && <>
      <label>Profile<select value={id} disabled={busy || confirm} onChange={e=>{select(e.target.value);setNotice('')}}>
        {[false,true].map(template=><optgroup key={String(template)} label={template?'Templates':'Your profiles'}>
          {rows.filter(p=>p.template===template).map(p=><option key={p.id} value={p.id}>{p.name}{!p.template?` · v${p.version}`:''}</option>)}
        </optgroup>)}
      </select></label>
      {current && <>
        <p className="profile-method">{current.instructions}</p>
        {confirm ? <><p>Delete {current.name}? Existing assignments keep their instructions.</p>
          <button disabled={busy} onClick={()=>void load({action:'delete',id,version:current.version})}>Confirm deletion</button>
          <button disabled={busy} onClick={()=>setConfirm(false)}>Cancel</button></> : <>
          <p>Paste this request into chat and add your task:</p><code>{prompt}</code>
          <div className="subagent-filters">
            <button disabled={busy} onClick={async()=>{try {await navigator.clipboard.writeText(prompt);setNotice('Copied. Add your task in chat.')} catch {setNotice('Select and copy the request above.')}}}>Copy request</button>
            <button disabled={busy} onClick={()=>{setNotice('');edit({source:current.template?undefined:current,name:current.template?'':current.name,instructions:current.instructions})}}>{current.template?'Customize':'Edit'}</button>
            <button disabled={busy} onClick={()=>{setNotice('');edit({name:'',instructions:''})}}>New profile</button>
            {!current.template && <button disabled={busy} onClick={()=>setConfirm(true)}>Delete</button>}
          </div>
        </>}
      </>}
    </>}
  </details>;
}
