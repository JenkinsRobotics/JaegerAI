import {useState} from 'react';
import {SettingsPage} from '../SettingsPage';
import {Icon} from '../app-shell/AppShell';
import {SETTINGS_ITEMS} from './catalog';
import './controls.css';
import {UpdateNotice} from './UpdateNotice';
export function SettingsHome(){const[query,setQuery]=useState('');const rows=SETTINGS_ITEMS.filter(s=>`${s.label} ${s.group} ${s.hint}`.toLowerCase().includes(query.toLowerCase()));return <SettingsPage title="Settings" hint="Your app, primary agent, connections and robot.">
<UpdateNotice/>
<input className="settings-search" type="search" aria-label="Search all settings" placeholder="Search settings" value={query} onChange={e=>setQuery(e.target.value)}/>
{[...new Set(rows.map(s=>s.group))].map(group=><section key={group} className="settings-section"><h2>{group}</h2><ul className="settings-links">{rows.filter(s=>s.group===group).map(s=><li key={s.id}><a href={'#'+s.id}><Icon name={s.icon}/><span>{s.label}<small>{s.hint}</small></span><Icon name="chevron-right"/></a></li>)}</ul></section>)}{!rows.length&&<p>No matching settings.</p>}
</SettingsPage>;}
