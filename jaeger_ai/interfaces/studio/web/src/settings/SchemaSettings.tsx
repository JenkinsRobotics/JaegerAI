import {useEffect,useId,useState} from 'react';
import { api } from "../api";
import {SettingsPage} from '../SettingsPage';
import {FIELD_COPY,SCHEMA_PAGES} from './catalog';
import './controls.css';
type Values=Record<string,Record<string,unknown>>;
type Property={type?:string;title?:string;description?:string;enum?:string[];minimum?:number;maximum?:number;minLength?:number;maxLength?:number;pattern?:string;anyOf?:Property[]};
type Schema={$defs:Record<string,{properties:Record<string,Property>}>;properties:Record<string,{$ref:string}>};
export function SchemaSettings({page}:{page:string}){
 const formId=useId();
 const cfg=SCHEMA_PAGES[page], [values,setValues]=useState<Values>(),[original,setOriginal]=useState<Values>(),[schema,setSchema]=useState<Schema>(),[error,setError]=useState(''),[notice,setNotice]=useState(''),[saving,setSaving]=useState(false);
 const load=async()=>{try{const [v,s]=await Promise.all([api<Values>('/api/settings'),api<Schema>('/api/settings/schema')]);setValues(v);setOriginal(v);setSchema(s);setError('');}catch(e){setError(String(e));}};
 useEffect(()=>{void load();},[page]);
 const properties=schema?.$defs[schema.properties[cfg.section].$ref.split('/').pop()!]?.properties;
 const dirty=values&&original&&JSON.stringify(values[cfg.section])!==JSON.stringify(original[cfg.section]);
 async function save(){if(!values||!original||!dirty||saving)return;setSaving(true);setError('');try{
  const changes=Object.fromEntries(cfg.fields.filter(k=>values[cfg.section][k]!==original[cfg.section][k]).map(k=>[k,values[cfg.section][k]]));
  if(changes.notify_tasks&&'Notification' in window&&Notification.permission==='default')await Notification.requestPermission();
  const r=await api<{settings:Values;restarted:boolean}>('/api/settings/patch',{changes:{[cfg.section]:changes},expected:{[cfg.section]:original[cfg.section]}});
  setValues(r.settings);setOriginal(r.settings);setNotice(r.restarted?'Saved. The runtime is restarting with these settings.':'Preferences saved.');
 }catch(e){setError(String(e));}finally{setSaving(false);}}
 return <SettingsPage title={cfg.title} hint={cfg.hint}>
  <div className="page-actions"><button type="submit" form={formId} disabled={!dirty||saving}>Save & apply</button></div>
  {error&&<p role="alert" className="settings-feedback error">{error}<button onClick={()=>void load()}>Reload settings</button></p>}{notice&&<p role="status" className="settings-feedback">{notice}</p>}
  {!values||!properties?<p>Loading…</p>:<form id={formId} className="settings-fields" onSubmit={e=>{e.preventDefault();void save();}}>{cfg.fields.map(key=>{
   const p=properties[key],v=values[cfg.section][key],id=`setting-${cfg.section}-${key}`,copy=FIELD_COPY[key],label=copy?.[0]||p.title||key,hint=copy?.[1]||p.description;
   const numeric=p.type==='number'||p.type==='integer';
   const change=(value:unknown)=>{setNotice('');setValues({...values,[cfg.section]:{...values[cfg.section],[key]:value}});};
   return <div className="setting-row" key={key}><div><label htmlFor={id}>{label}</label>{hint&&<p id={id+'-hint'}>{hint}</p>}</div>
    {p.type==='boolean'?<input id={id} disabled={saving} role="switch" aria-describedby={hint?id+'-hint':undefined} type="checkbox" checked={!!v} onChange={e=>change(e.target.checked)} />:
     p.enum?<select id={id} disabled={saving} aria-describedby={hint?id+'-hint':undefined} value={String(v)} onChange={e=>change(e.target.value)}>{p.enum.map(option=><option key={option}>{option}</option>)}</select>:
     <input id={id} disabled={saving} aria-describedby={hint?id+'-hint':undefined} type={numeric?'number':key==='accent'?'color':'text'} required={numeric||Boolean(p.minLength)} min={p.minimum} max={p.maximum} step={p.type==='integer'?1:'any'} minLength={p.minLength} maxLength={p.maxLength} pattern={p.pattern} value={String(v??'')} onChange={e=>change(numeric&&e.target.value!==''?Number(e.target.value):e.target.value)} />}
   </div>;
  })}</form>}
 </SettingsPage>;
}
