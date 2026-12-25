/*! Adapted from Hermes Desktop PortalFreeTierSignIn, FreeTierSignInDialog
 * and CloudMachinesPanel AccountMenu (including account.css).
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE. */
import {useLayoutEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {Loader2, RefreshCw, X} from 'lucide-react';
import type {PopupProps} from './shared';
import './account.css';

// FooterAPI returns a gateway-local handoff path, never a provider URL.
function signInPath(path: string) {
  const url = new URL(path, location.origin);
  if (!path.startsWith('/v1/account/') || /[\\\s\x00-\x1f\x7f]/.test(path) ||
      url.origin !== location.origin || !url.pathname.startsWith('/v1/account/') ||
      /%(?:2f|5c|25|00|0a|0d)/i.test(url.pathname)) throw Error('Invalid sign-in path');
  return url.pathname + url.search + url.hash;
}

export default function Popup({gateway, back, anchor, account, refresh}: PopupProps) {
  const panel = useRef<HTMLDialogElement>(null);
  const [phase, setPhase] = useState<'offer' | 'pending' | 'failed'>('offer');
  const signedIn = !!account.trim();
  const busy = phase === 'pending';
  const unavailable = !gateway.footer?.signIn;

  useLayoutEffect(() => {
    const box = panel.current!;
    if (!signedIn) box.showModal();
    else box.show();
    function place() {
      if (!signedIn) return;
      const rect = anchor.getBoundingClientRect();
      const top = rect.top - box.offsetHeight - 6;
      box.style.left = `${Math.max(8, Math.min(rect.right - box.offsetWidth, innerWidth - box.offsetWidth - 8))}px`;
      box.style.top = `${Math.max(8, Math.min(top >= 8 ? top : rect.bottom + 6, innerHeight - box.offsetHeight - 8))}px`;
    }
    place();
    box.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus({preventScroll:true});
    window.addEventListener('resize', place);
    document.addEventListener('scroll', place, true);
    return () => {
      window.removeEventListener('resize', place);
      document.removeEventListener('scroll', place, true);
      box.close();
      anchor.focus({preventScroll:true});
    };
  }, [anchor, signedIn]);

  useLayoutEffect(() => {
    function outside(e: PointerEvent) {
      const box = panel.current;
      if (!box || anchor.contains(e.target as Node)) return;
      const r = box.getBoundingClientRect();
      // Native modal backdrops retarget pointer events to the dialog itself.
      if (!box.contains(e.target as Node) || (e.target === box &&
          (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom))) back();
    }
    function escape(e: KeyboardEvent) {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      back();
    }
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', escape, true);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', escape, true);
    };
  }, [anchor, back]);

  async function signIn() {
    if (!gateway.footer || busy || signedIn) return;
    const owner = panel.current;
    setPhase('pending');
    try {
      const path = signInPath(await gateway.footer.signIn());
      if (owner?.open && owner === panel.current) location.assign(path);
    } catch {
      if (owner?.open && owner === panel.current) setPhase('failed');
    }
  }

  return createPortal(
    <dialog key={String(signedIn)} ref={panel} className={`nd-account ${signedIn ? 'nd-account-menu' : 'nd-account-offer'}`}
      aria-label={signedIn ? 'Jaeger account' : 'Sign in to Jaeger'} onCancel={e => {e.preventDefault(); back();}}>
      {signedIn ? <>
        <button type="button" onClick={() => {refresh(); back();}}><RefreshCw size={14}/>Refresh</button>
        <form method="get" action="/web/members"><button type="submit">Manage members</button></form>
        <form method="post" action="/web/logout"><button type="submit">Sign out</button></form>
        <p>Signed in as <bdi>{account}</bdi></p>
      </> : <>
        <header>
          <h2>Sign in to Jaeger</h2>
          <p role="status">{unavailable ? 'Account sign-in is unavailable on this gateway.' :
            busy ? <><Loader2 size={12}/>Preparing sign-in…</> :
            phase === 'failed' ? 'Jaeger couldn’t start sign-in. Please try again.' :
            'Continue in your browser to connect your Jaeger account.'}</p>
        </header>
        <footer>
          <button type="button" onClick={back}>{unavailable ? 'Done' : busy ? 'Cancel' : 'Not now'}</button>
          {!unavailable && !busy && <button type="button" className="nd-account-primary" onClick={signIn}>
            {phase === 'failed' ? 'Try again' : 'Sign in'}
          </button>}
        </footer>
        <button type="button" className="nd-account-close" aria-label="Close" onClick={back}><X size={16}/></button>
      </>}
    </dialog>, document.body);
}
