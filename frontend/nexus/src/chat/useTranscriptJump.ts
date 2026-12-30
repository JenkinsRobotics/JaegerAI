import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import type { ChatState } from './state.ts';

// Track arrivals only while reading older messages in this open conversation.
export function useTranscriptJump(scroller: RefObject<HTMLDivElement | null>, state: ChatState, pinned: boolean) {
  const seen = useRef<string | undefined>(undefined);
  const reading = useRef(false);
  const [label, setLabel] = useState('Jump to bottom');
  const live = Boolean(state.pending);
  const rows = state.rows;
  const tail = rows[rows.length - 1]?.id;

  useLayoutEffect(() => {
    seen.current = tail;
    reading.current = false;
  }, [state.sessionId]);

  function destination(el: HTMLDivElement) {
    if (live) return { label: 'Follow live reply' };
    const bottom = { label: 'Jump to bottom' };
    if (reading.current || !tail) return bottom;
    const node = (id: string) => el.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(id)}"]`);
    const start = el.getBoundingClientRect().top + el.clientTop;
    const lastSeen = seen.current === tail ? rows.length - 1 : rows.findIndex(r => r.id === seen.current);
    if (lastSeen >= 0 && rows.length - lastSeen > 2) {
      const unread = rows.slice(lastSeen + 1).filter(r => r.kind === 'message' || r.kind === 'reply');
      if (unread.length > 1) {
        const first = node(unread[0].id);
        if (first && first.getBoundingClientRect().top > start + 1) {
          return { label: 'Jump to first unread', target: first };
        }
      }
    }
    const latest = node(tail);
    if (latest?.classList.contains('nx-chat-row-assistant')) {
      const rect = latest.getBoundingClientRect();
      if (rect.height > el.clientHeight && rect.top > start + 1) {
        return { label: 'Read latest reply', target: latest };
      }
    }
    return bottom;
  }

  useLayoutEffect(() => {
    const el = scroller.current;
    if (pinned) {
      seen.current = tail;
      reading.current = false;
      return;
    }
    if (!el) return;
    const update = () => setLabel(destination(el).label);
    update();
    el.addEventListener('scroll', update, { passive: true });
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    observer?.observe(el);
    if (el.firstElementChild) observer?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener('scroll', update);
      observer?.disconnect();
    };
  }, [pinned, tail, live, state.sessionId, rows]);

  return { label, readTop(el: HTMLDivElement) {
    const action = destination(el);
    if (!('target' in action) || !action.target) return null;
    reading.current = true;
    setLabel('Jump to bottom');
    return el.scrollTop + action.target.getBoundingClientRect().top - el.getBoundingClientRect().top - el.clientTop;
  } };
}
