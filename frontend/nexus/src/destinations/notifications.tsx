/// <reference types="vite/client" />
/*! Adapted from Hermes Desktop discovery/notification-tray, tray-items and discovery.css.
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
SOFTWARE.

---

Third-Party Credentials and Fork Notice

Open-source forks and redistributions of Hermes Agent need their own Google
Cloud OAuth client and must not reuse Nous Research's Google Cloud OAuth Client
ID. A fork's or redistribution's own OAuth client will not get Connect with
Gemini access unless it is approved by Google. The MIT License above applies to
the software source code and does not grant permission to reuse Nous Research's
registered client credentials.
*/
import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {Bell, X} from 'lucide-react';
import type {TrayNotice} from '../gateway/types';
import type {PopupProps} from './shared';
import './notifications.css';

export default function Popup({gateway, go, back, anchor, refresh}: PopupProps) {
  const api = gateway.footer;
  const tray = useRef<HTMLDivElement>(null);
  const [items, setItems] = useState<TrayNotice[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);

  useLayoutEffect(() => {
    const node = tray.current!;
    function place() {
      const rect = anchor.getBoundingClientRect();
      const {offsetWidth: w, offsetHeight: h} = node;
      const right = rect.right + 8;
      const x = right + w <= innerWidth - 8 ? right : rect.left - w - 8;
      node.style.left = `${Math.max(8, x)}px`;
      node.style.top = `${Math.max(16, Math.min(innerHeight - h - 16, rect.bottom - h))}px`;
    }
    place();
    node.focus({preventScroll: true});
    const observer = new ResizeObserver(place);
    observer.observe(node);
    observer.observe(anchor);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [anchor]);

  useEffect(() => {
    function outside(event: PointerEvent) {
      const path = event.composedPath();
      if (!path.includes(anchor) && tray.current && !path.includes(tray.current)) back();
    }
    function escape(event: KeyboardEvent) {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      back();
      anchor.focus({preventScroll: true});
    }
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', escape, true);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', escape, true);
    };
  }, [anchor, back]);

  useEffect(() => {
    let active = true;
    setItems(null);
    setError('');
    if (!api) return;
    api.notifications().then(list => {
      if (active) setItems(list);
    }).catch(() => {
      if (active) setError('Notifications are unavailable.');
    });
    return () => { active = false; };
  }, [api, reload]);

  // FooterAPI has no separate seen-on-open flag. Only explicit reads change unread state.
  const unread = items?.filter(item => item.unread).map(item => item.id) ?? [];
  async function update(id?: string) {
    if (!api || busy) return;
    setBusy(true);
    setError('');
    tray.current?.focus({preventScroll: true});
    try {
      if (id === undefined) await api.markRead(unread);
      else await api.dismiss(id);
      refresh();
      setReload(value => value + 1);
      setItems(null);
    } catch {
      setError(id === undefined ? 'Could not mark notifications as read.' : 'Could not dismiss this notification.');
    } finally {
      setBusy(false);
    }
  }

  return createPortal(
    <div className="nd-notifications" ref={tray} role="dialog" aria-label="Notifications"
      tabIndex={-1} data-slot="notification-tray">
      <h2>Notifications &amp; updates</h2>
      {error && <p role="alert">{error}</p>}
      {!api ? <p role="status">Notifications are unavailable.</p> : !items ? (
        error ? <button onClick={() => setReload(value => value + 1)}>Retry</button>
          : <p role="status">Loading notifications…</p>
      ) : !items.length ? <p>Nothing new right now.</p> : (
        <ul>{items.map(item => (
          <li key={item.id}>
            <article data-slot="tray-card" data-unseen={item.unread || undefined}>
              <Bell size={16} aria-hidden />
              <div>
                <h3>{item.title}{item.unread && <span>New</span>}</h3>
                {item.body && <p>{item.body}</p>}
              </div>
              <button type="button" title="Dismiss" aria-label={`Dismiss ${item.title}`}
                disabled={busy} onClick={() => update(item.id)}><X size={14} aria-hidden /></button>
            </article>
          </li>
        ))}</ul>
      )}
      <footer>
        <button type="button" onClick={() => go('settings:notifications')}>Notification settings</button>
        {unread.length > 0 && <button type="button" disabled={busy} onClick={() => update()}>Mark all read</button>}
      </footer>
      <p>Updates stay here until you clear them.</p>
    </div>, document.body
  );
}
