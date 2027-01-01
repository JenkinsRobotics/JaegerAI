import {useEffect, useState} from 'react';
import {PHONE_CHOICES, phoneMenu, phoneTabs, type DestinationDef} from './destinations.ts';

const key = 'nexus.phone.tabs.v1';
const changed = 'nexus-phone-tabs-changed';

function readTabs() {
  try { return phoneTabs(JSON.parse(localStorage.getItem(key) ?? 'null')); }
  catch { return phoneTabs(null); }
}

export function usePhoneTabs() {
  const [tabs, setTabs] = useState(readTabs);
  useEffect(() => {
    const local = (event: Event) => setTabs(phoneTabs((event as CustomEvent).detail));
    const other = (event: StorageEvent) => {
      if (event.key === key || event.key === null) setTabs(readTabs());
    };
    window.addEventListener(changed, local);
    window.addEventListener('storage', other);
    return () => {
      window.removeEventListener(changed, local);
      window.removeEventListener('storage', other);
    };
  }, []);
  return [tabs, (ids: string[]) => {
    const next = phoneTabs(ids).map(d => d.id);
    window.dispatchEvent(new CustomEvent(changed, {detail: next}));
    try { localStorage.setItem(key, JSON.stringify(next)); return true; }
    catch { return false; }
  }] as const;
}

export function PhoneEditor({tabs, change}: {tabs: DestinationDef[]; change: (ids: string[]) => boolean}) {
  const [saved, save] = useState(true);
  const shortcuts = phoneMenu(tabs).slice(0, 4);
  return <details style={{padding:'0.75rem',fontSize:'0.85rem'}}>
    <summary style={{cursor:'pointer'}}>Phone menu shortcuts</summary>
    <p>Choose the first four destinations in the phone menu on this device. Other main pages stay below them.</p>
    {shortcuts.map((d, i) => <label key={i} style={{display:'flex',alignItems:'center',gap:'0.5rem',minHeight:44}}>
      {i + 1}<select aria-label={`Phone shortcut ${i + 1}`} value={d.id} style={{minWidth:0,width:'100%',minHeight:44}} onChange={e => {
        const ids = shortcuts.map(t => t.id);
        const j = ids.indexOf(e.target.value);
        if (j >= 0) ids[j] = d.id;
        ids[i] = e.target.value;
        save(change([...ids, 'more']));
      }}>{PHONE_CHOICES.filter(t => t.tier !== 'footer').map(t => <option key={t.id} value={t.id}>{t.label}</option>)}</select>
    </label>)}
    <button type="button" onClick={() => save(change([]))}>Reset shortcuts</button>
    {!saved && <p role="status">Changed for this visit only.</p>}
  </details>;
}
