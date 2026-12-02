import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {Updates} from './Updates';
import {api} from '../api';
vi.mock('../api',()=>({api:vi.fn()}));
vi.mock('./LegacyUpgrade',()=>({LegacyUpgrade:()=>null}));
const initial={version:'1.6.0',installation:'package',automatic:true,can_install:true,can_restart:true,releases:'https://example.test/releases',latest_release:'v1.6.1',update_available:true,extras:['desktop'],available_extras:['desktop','mcp'],extras_source:'recorded'};
afterEach(()=>{cleanup();vi.clearAllMocks();});
it('installs explicitly, shows the still-running old version, and offers restart',async()=>{
 let state={...initial} as any;
 vi.mocked(api).mockImplementation(async(path,body)=>{
  if(path==='/api/updates/install') {expect(body).toEqual({tag:'v1.6.1',extras:['desktop']});state={...state,pending_version:'v1.6.1',phase:'ready'};}
  return state;
 });
 render(<Updates/>);
 await screen.findByRole('button',{name:'Install v1.6.1'});
 expect(vi.mocked(api).mock.calls.every(([path])=>path==='/api/updates')).toBe(true);
 fireEvent.click(screen.getByRole('button',{name:'Install v1.6.1'}));
 await screen.findByRole('button',{name:'Restart now'});
 expect(screen.getByText(/still running 1.6.0 until restart/)).toBeTruthy();
});
it('shows pip failure and keeps install retry available',async()=>{
 let state={...initial} as any;
 vi.mocked(api).mockImplementation(async(path)=>{
  if(path==='/api/updates/install')state={...state,phase:'failed',error:'Network disconnected'};
  return state;
 });
 render(<Updates/>);fireEvent.click(await screen.findByRole('button',{name:'Install v1.6.1'}));
 await waitFor(()=>expect(screen.getByRole('alert').textContent).toContain('Network disconnected'));
 expect(screen.getByRole('button',{name:'Install v1.6.1'}).hasAttribute('disabled')).toBe(false);
});
it('persists automatic check opt-out and hides install for managed applications',async()=>{
 vi.mocked(api).mockResolvedValue({...initial,can_install:false,installation:'managed',message:'Update through the project installer.'});
 render(<Updates/>);
 fireEvent.click(await screen.findByLabelText('Check automatically at startup and daily'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/api/updates/preferences',{automatic:false}));
 expect(screen.queryByRole('button',{name:'Install v1.6.1'})).toBeNull();
});
it('requires an explicit repair choice before same-version reinstall',async()=>{
 vi.mocked(api).mockResolvedValue({...initial,latest_release:'v1.6.0',update_available:false});
 render(<Updates/>);
 const button=await screen.findByRole('button',{name:'Reinstall v1.6.0'});
 expect(button.hasAttribute('disabled')).toBe(true);
 fireEvent.click(screen.getByLabelText('Reinstall this release'));fireEvent.click(button);
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/api/updates/install',{tag:'v1.6.0',extras:['desktop'],reinstall:true}));
});
it('requires reviewing legacy extras rather than silently assuming them',async()=>{
 vi.mocked(api).mockResolvedValue({...initial,extras_source:'review'});
 render(<Updates/>);
 const button=await screen.findByRole('button',{name:'Install v1.6.1'});
 expect(button.hasAttribute('disabled')).toBe(true);
 fireEvent.click(screen.getByLabelText('I reviewed the extras for this installation'));
 expect(button.hasAttribute('disabled')).toBe(false);
});
