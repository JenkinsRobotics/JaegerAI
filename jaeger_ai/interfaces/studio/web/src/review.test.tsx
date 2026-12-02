import { expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { accessLevel } from './access';
import { useChatTabs } from './useChatTabs';
import type { Tool } from './App';
it('never infers read-only access from how many tools are disabled', () => {
 const tools = [...Array.from({length:25}, (_,i) => ({name:`unknown${i}`, side_effect:'unknown'})), {name:'write', side_effect:'write'}, {name:'read', side_effect:'read'}] as Tool[];
 const disabled = tools.slice(0,25).map(t=>t.name);
 expect(accessLevel({tools_enabled:true,disabled_tools:disabled},tools)).toBe('custom');
 expect(accessLevel({tools_enabled:true,disabled_tools:[...disabled,'write']},tools)).toBe('read');
 expect(accessLevel({tools_enabled:true,disabled_tools:disabled},[])).toBe('custom');
});
it('closes the active tab only after a successful asynchronous switch', async () => {
 localStorage.setItem('agent-chat-tabs',JSON.stringify(['a','b']));
 let complete: () => void = () => {};
 function Harness() {
  const [session,setSession]=useState('b'),[busy,setBusy]=useState(false);
  const {tabs,closeTab}=useChatTabs([{id:'a',title:'A',created:0,updated:0,turns:0},{id:'b',title:'B',created:0,updated:0,turns:0}],session,busy,id=>{setBusy(true);complete=()=>{setSession(id);setBusy(false);};});
  return <><output>{tabs.join(',')}</output><button onClick={()=>closeTab('b')}>Close B</button><button onClick={()=>complete()}>Finish switch</button></>;
 }
 render(<Harness/>); fireEvent.click(screen.getByText('Close B'));
 expect(screen.getByRole('status').textContent).toBe('a,b');
 fireEvent.click(screen.getByText('Finish switch'));
 await waitFor(()=>expect(screen.getByRole('status').textContent).toBe('a'));
 expect(JSON.parse(localStorage.getItem('agent-chat-tabs')!)).toEqual(['a']);
});

it('dictation releases the microphone when its composer unmounts', async () => {
 const {VoiceButtons}=await import('./VoiceButtons');
 const {vi}=await import('vitest');
 const fetch=vi.fn(async()=>({ok:true,json:async()=>({recording:true})}));vi.stubGlobal('fetch',fetch);
 const view=render(<VoiceButtons settings={{voice:{enabled:false,microphone_enabled:false}} as any} busy={false} onText={()=>{}} onSaved={()=>{}} onError={()=>{}}/>);
 fireEvent.click(screen.getByRole('button',{name:'Dictate'}));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Stop and write what I said'})).toBeTruthy());
 expect(screen.getByRole('button',{name:'Voice mode'}).hasAttribute('disabled')).toBe(true);
 view.unmount();await waitFor(()=>expect(fetch.mock.calls.some((call:any)=>call[0]==='/api/dictate/cancel')).toBe(true));vi.unstubAllGlobals();
});
