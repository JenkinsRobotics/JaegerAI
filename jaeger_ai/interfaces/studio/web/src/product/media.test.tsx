import {render,screen,cleanup} from '@testing-library/react';
import {afterEach,it,expect} from 'vitest';
import {GatewayMedia} from './GatewayMedia';
afterEach(cleanup);
it('uses the authenticated same-origin media proxy and preserves captions',()=>{
 render(<GatewayMedia items={[{kind:'video',url:'/agent/media/s/clip.mp4',gateway_url:'/v1/media/s/clip.mp4',title:'Result',caption:'Edited clip'}]}/>);
 expect(document.querySelector('video')?.getAttribute('src')).toBe('/workspace-api/v1/media/s/clip.mp4');
 expect(screen.getByText('Edited clip')).toBeTruthy();
 expect(document.querySelector('video')?.autoplay).toBe(false);
});
it('does not load arbitrary remote or script URLs as media',()=>{
 render(<GatewayMedia items={[{kind:'image',url:'https://example.test/tracker'},{kind:'image',url:'javascript:alert(1)'}]}/>);
 expect(document.querySelector('img')).toBeNull();
});
