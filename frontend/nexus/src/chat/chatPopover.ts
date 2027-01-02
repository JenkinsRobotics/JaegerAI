import { isIOSHost } from '../shell/iosBridge.ts';

type Edges = Pick<DOMRect, 'top'|'bottom'|'left'|'right'>;

// A fixed composer popup is portaled to the document. Workspace menus stay in
// their positioned bar. Do placement in viewport coordinates, then translate.
export function menuBounds(view: Edges, edge: Edges, start: number, width: number) {
  const left = Math.max(view.left + 6, Math.min(start, view.right - width - 6));
  const above = edge.top - view.top > view.bottom - edge.bottom;
  const y = above ? Math.min(edge.top - 6, view.bottom - 6) : Math.max(edge.bottom + 6, view.top + 6);
  const height = (above ? y - view.top : view.bottom - y) - 6;
  // A panned keyboard can leave the trigger itself outside the visible area.
  if (height < 80) return { left, above: false, y: view.top + 6, height: Math.max(1, view.bottom - view.top - 12) };
  return { left, above, y, height };
}

export function observeChatMenu(box: HTMLElement, trigger: HTMLElement, kind: string) {
  const bar = trigger.matches('.nx-wt-bar') ? trigger : null;
  const row = bar ?? trigger.closest('.nx-chat-composer-row') ?? trigger;
  const pane = trigger.closest('.nx-chat-main');
  const shell = trigger.closest('.jg-shell');
  const vv = window.visualViewport;
  const compact = matchMedia('(max-width: 599px), (max-height: 499px) and (max-width: 960px)');
  function place() {
    const mobile = isIOSHost() || compact.matches;
    if (bar && !mobile) {
      for (const key of ['max-width','max-height','left','top','bottom']) box.style.removeProperty(key);
      return;
    }
    const view = {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
    if (mobile) {
      if (vv) Object.assign(view, {left: vv.offsetLeft, top: vv.offsetTop,
        right: vv.offsetLeft + vv.width, bottom: vv.offsetTop + vv.height});
      for (const parent of [pane, shell]) {
        if (!parent) continue;
        const r = parent.getBoundingClientRect();
        view.left = Math.max(view.left, r.left);
        view.top = Math.max(view.top, r.top);
        view.right = Math.min(view.right, r.right);
        view.bottom = Math.min(view.bottom, r.bottom);
      }
    }
    box.style.maxWidth = Math.max(1, view.right - view.left - 12) + 'px';
    const anchor = trigger.getBoundingClientRect();
    const start = bar ? anchor.left + 4 : ['attach','link'].includes(kind) ? anchor.left : anchor.right - box.offsetWidth;
    const pos = menuBounds(view, row.getBoundingClientRect(), start, box.offsetWidth);
    const originY = bar ? anchor.top + bar.clientTop : 0;
    box.style.left = (pos.left - (bar ? anchor.left + bar.clientLeft : 0)) + 'px';
    box.style.maxHeight = Math.min(pos.height, bar ? 420 : Infinity) + 'px';
    box.style.bottom = pos.above ? (originY + (bar?.clientHeight ?? innerHeight) - pos.y) + 'px' : 'auto';
    box.style.top = pos.above ? 'auto' : (pos.y - originY) + 'px';
  }
  place();
  const observer = new ResizeObserver(place);
  for (const node of [row, pane, shell]) if (node) observer.observe(node);
  const events = new AbortController();
  const options = {signal: events.signal, passive: true};
  window.addEventListener('resize', place, options);
  window.addEventListener('scroll', place, {...options, capture: true});
  vv?.addEventListener('resize', place, options);
  vv?.addEventListener('scroll', place, options);
  window.addEventListener('jaeger:ios-scene', place, options);
  return () => { observer.disconnect(); events.abort(); };
}
