import {useEffect, useState} from 'react';

type Identity = Record<string,string>;
const labels = {
  callsign:'Callsign', expertise:'Expertise', backstory:'Backstory · fictional',
  personality:'Personality & humor', values:'Values', blind_spot:'Blind spot',
  ambition:'Ambition', relationships:'Team relationships', pronouns:'Pronouns',
  voice:'Speaking style', appearance:'Appearance description',
};

export function IdentityFields({data,change,busy}:{data:Identity;change:(value:Identity)=>void;busy:boolean}) {
  return <div className="native-identity-fields">{Object.entries(labels).map(([key,label])=>
    <label key={key}>{label}
      <textarea disabled={busy} rows={key==='backstory'?4:2} maxLength={key==='callsign'?80:480}
        value={data[key]??''} onChange={e=>change({...data,[key]:e.target.value})}/>
    </label>)}
  </div>;
}

export function IdentityEditor({id,request}:{id:string;request:(id:string,data?:Identity)=>Promise<Identity>}) {
  const [saved,setSaved]=useState<Identity>();
  const [draft,edit]=useState<Identity>();
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState('');
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    let active=true;
    setNotice('');
    request(id).then(data=>{if(active)setSaved(data)},()=>{if(active)setNotice('Identity unavailable.')});
    return ()=>{active=false};
  },[request,id,attempt]);
  async function save(){
    if(!draft||busy)return;
    setBusy(true);
    try {
      setSaved(await request(id,draft)); edit(undefined); setNotice('Saved for the next message.');
    } catch {setNotice('Could not confirm save. Check the text length and connection.');}
    finally {setBusy(false)}
  }
  if(!saved)return <p role="status">{notice||'Loading identity…'} {notice&&<button onClick={()=>retry(n=>n+1)}>Retry</button>}</p>;
  return <section className="native-identity">
    <h2>Agent identity</h2>
    {draft?<form onSubmit={e=>{e.preventDefault();void save()}}>
      <IdentityFields data={draft} change={edit} busy={busy}/>
      <button type="button" disabled={busy} onClick={()=>{edit(undefined);setNotice('')}}>Cancel</button>
      <button className="agent-open-chat" disabled={busy}>{busy?'Saving…':'Save identity'}</button>
    </form>:<>
      <h3>{saved.callsign} {saved.pronouns&&<small>· {saved.pronouns}</small>}</h3>
      <dl>{Object.entries(labels).map(([key,label])=>key!=='callsign'&&key!=='pronouns'&&saved[key]?
        <div key={key}><dt>{label}</dt><dd>{saved[key]}</dd></div>:null)}</dl>
      <button onClick={()=>{edit(saved);setNotice('')}}>Edit identity</button>
    </>}
    <p role="status">{notice}</p>
  </section>;
}
