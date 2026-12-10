import {act,cleanup,render,screen,fireEvent} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import {setStudioCanonicalWsDefault} from '../canonical/wsTransportFlag';
import {GatewayBrowser} from './GatewayBrowser';

afterEach(()=>{cleanup();vi.unstubAllGlobals();setStudioCanonicalWsDefault(true);});

it('opens only this conversation’s browser events and closes its stream',()=>{
  setStudioCanonicalWsDefault(false);
  let stream: MockEvents;
  class MockEvents {
    onmessage?: (event:{data:string})=>void;
    close=vi.fn();
    constructor(){stream=this;}
  }
  vi.stubGlobal('EventSource',MockEvents);
  const view=render(<GatewayBrowser session="chat-one"/>);
  const send=(session:string,url:string)=>act(()=>stream.onmessage?.({data:JSON.stringify({event:'browser',session,data:{url}})}));
  send('chat-two','https://example.test');
  send('chat-one','javascript:alert(1)');
  expect(screen.queryByLabelText('Agent browser')).toBeNull();
  send('chat-one','https://youtu.be/abcdefghijk');
  expect(screen.getByTitle('Agent browser').getAttribute('src')).toBe('https://www.youtube-nocookie.com/embed/abcdefghijk?autoplay=1&rel=0');
  fireEvent.click(screen.getByLabelText('Close agent browser'));
  expect(screen.queryByLabelText('Agent browser')).toBeNull();
  view.unmount();
  expect(stream!.close).toHaveBeenCalledOnce();
});
