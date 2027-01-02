// WKWebView can report the same keyboard via native overlap, a shorter layout,
// and a panned visual viewport. Only the still-covered part costs layout space.
export function typingRect(layout: number, resting: number, visual: number, offset: number, native: number, editing: boolean) {
  const resized = Math.max(0, resting - layout);
  if (!native && layout - visual <= 100 && !(editing && resized > 100)) return null;
  const remaining = Math.max(0, native - resized);
  // During dismissal WebKit may retain the previous pan for one frame.
  const top = Math.max(0, Math.min(layout - visual, offset));
  const height = Math.max(1, Math.min(visual, layout - top, layout - remaining));
  return {top, height};
}

// WKWebView can move the document independently of visualViewport.offsetTop.
// Anchor the shell in page coordinates while leaving transcript scroll alone.
export function keyboardPageTop(offset: number, scroll: number) {
  return Math.max(0, scroll) + offset;
}

export function observeKeyboard(setOpen: (open: boolean) => void) {
  const vv = window.visualViewport;
  const root = document.documentElement;
  const style = root.style;
  let native = root.dataset.jaegerKeyboard === 'open' ? parseFloat(style.getPropertyValue('--jaeger-keyboard-height')) || 0 : 0;
  let resting = window.innerHeight;
  let width = window.innerWidth;
  function reset() {
    delete root.dataset.typingShort;
    style.removeProperty('--jg-typing-height');
    style.removeProperty('--jg-typing-top');
    style.removeProperty('--jg-typing-page-top');
  }
  let frame = 0;
  let aligning = false;
  function alignPage(open: boolean) {
    if (root.dataset.jaegerHost !== 'ios' || (!open && !aligning)) return;
    aligning = open;
    // WKWebView scrolls the page to reveal the caret after the keyboard
    // transition. Only nested views (history, input, sheets) own scrolling.
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      if (vv && Math.abs(vv.scale - 1) > 0.01) return;
      if (window.scrollY) window.scrollTo({top: 0, behavior: 'instant'});
      if (open) measure(false);
    });
  }
  function measure(event?: Event | false) {
    if (vv && Math.abs(vv.scale - 1) > 0.01) return;
    const layout = window.innerHeight;
    const visual = vv?.height ?? layout;
    const editing = !!document.activeElement?.matches('textarea,input,[contenteditable=true]');
    if (width !== window.innerWidth || (!native && !editing && layout - visual <= 100)) {
      width = window.innerWidth;
      resting = layout;
    } else {
      resting = Math.max(resting, layout);
    }
    const rect = typingRect(layout, resting, visual, vv?.offsetTop ?? 0, native, editing);
    if (rect) {
      if (rect.height < 260) root.dataset.typingShort = 'true';
      else delete root.dataset.typingShort;
      style.setProperty('--jg-typing-top', rect.top + 'px');
      style.setProperty('--jg-typing-page-top', keyboardPageTop(rect.top, window.scrollY) + 'px');
      style.setProperty('--jg-typing-height', rect.height + 'px');
    } else reset();
    if (event !== false) alignPage(!!rect);
    setOpen(!!rect);
  }
  function keyboard(event: Event) {
    const detail = (event as CustomEvent<{ visible: boolean; height: number }>).detail;
    native = detail?.visible && Number.isFinite(detail.height) ? Math.max(0, detail.height) : 0;
    measure();
  }
  const listeners = new AbortController();
  const options = { passive: true, signal: listeners.signal };
  vv?.addEventListener('scroll', measure, options);
  vv?.addEventListener('resize', measure, options);
  window.addEventListener('resize', measure, options);
  window.addEventListener('scroll', measure, options);
  window.addEventListener('focusin', measure, options);
  window.addEventListener('orientationchange', measure, options);
  window.addEventListener('focusout', measure, options);
  window.addEventListener('jaeger:ios-keyboard', keyboard, options);
  measure();
  return () => {
    cancelAnimationFrame(frame);
    listeners.abort();
    reset();
  };
}
