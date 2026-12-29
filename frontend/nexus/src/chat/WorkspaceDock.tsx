import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

// Keep the chat's actual workspace controls and callbacks, even when docked.
export function WorkspaceDock({ sid, children }: { sid: string | null; children: ReactNode }) {
  const marker = useRef<HTMLSpanElement>(null);
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const host = document.querySelector<HTMLElement>('.nx-workspace-slot');
    const composer = marker.current?.parentElement;
    if (!host || !composer) { setSlot(null); return; }
    const sync = () => setSlot(host.dataset.sid === (sid ?? '') && host.offsetHeight && composer.offsetWidth ? host : null);
    const size = new ResizeObserver(sync);
    const session = new MutationObserver(sync);
    size.observe(host);
    size.observe(composer);
    session.observe(host, { attributes: true, attributeFilter: ['data-sid'] });
    sync();
    return () => { size.disconnect(); session.disconnect(); };
  }, [sid]);
  return <><span hidden ref={marker}/>{slot ? createPortal(children, slot) : children}</>;
}
