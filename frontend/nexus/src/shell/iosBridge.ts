// Typed bridge from frontend/nexus to the native Jaeger iOS / iPadOS WKWebView shell.
// All calls are safe no-ops on desktop browsers and macOS when `webkit.messageHandlers.jaegerIOS` is absent.

export type IOSHapticStyle = 'light' | 'medium' | 'heavy' | 'selection' | 'success' | 'warning' | 'error';

export type IOSLiveActivityPayload = {
  action: 'start' | 'update' | 'end';
  sessionId: string;
  title: string;
  step: string;
  progress?: number;
  needsApproval?: boolean;
};

export type IOSIntentDetail = {
  action: string;
  sessionId?: string;
  requestId?: string;
  prompt?: string;
};

export type IOSShareDetail = {
  text?: string;
  url?: string;
};

export type IOSNetworkDetail = {
  online: boolean;
  interface: string;
  constrained: boolean;
  expensive: boolean;
};

type WebKitWindow = Window & {
  webkit?: {
    messageHandlers?: {
      jaegerIOS?: {
        postMessage?: (message: unknown) => void;
      };
    };
  };
};

function getHandler(win: Window | undefined = typeof window !== 'undefined' ? window : undefined) {
  return (win as WebKitWindow | undefined)?.webkit?.messageHandlers?.jaegerIOS;
}

export function isIOSHost(
  win: Window | undefined = typeof window !== 'undefined' ? window : undefined,
  doc: Document | undefined = typeof document !== 'undefined' ? document : undefined,
): boolean {
  if (getHandler(win)?.postMessage) return true;
  return doc?.documentElement?.dataset?.jaegerHost === 'ios';
}

export function postIOSMessage(
  message: Record<string, unknown>,
  win: Window | undefined = typeof window !== 'undefined' ? window : undefined,
): boolean {
  const handler = getHandler(win);
  if (!handler?.postMessage) return false;
  try {
    handler.postMessage(message);
    return true;
  } catch {
    return false;
  }
}

export function triggerIOSHaptic(style: IOSHapticStyle = 'light', win?: Window): boolean {
  return postIOSMessage({ type: 'haptic', style }, win);
}

export function syncIOSLiveActivity(payload: IOSLiveActivityPayload, win?: Window): boolean {
  const msg: Record<string, unknown> = {
    type: 'liveActivity',
    action: payload.action,
    sessionId: payload.sessionId,
    title: payload.title,
    step: payload.step,
    needsApproval: Boolean(payload.needsApproval),
  };
  if (typeof payload.progress === 'number' && Number.isFinite(payload.progress)) {
    msg.progress = Math.max(0, Math.min(1, payload.progress));
  }
  return postIOSMessage(msg, win);
}

export function setIOSAudioSession(mode: 'voice' | 'idle', win?: Window): boolean {
  return postIOSMessage({ type: 'audioSession', mode }, win);
}

export function syncIOSHandoff(sessionId: string, title: string, win?: Window): boolean {
  if (!sessionId) return false;
  return postIOSMessage({ type: 'handoff', sessionId, title }, win);
}

export function notifyIOS(title: string, body: string, win?: Window): boolean {
  return postIOSMessage({ type: 'notify', title, body }, win);
}

export function openIOSGatewaySwitcher(win?: Window): boolean {
  return postIOSMessage({ type: 'openGatewaySwitcher' }, win);
}

export function formatSharedCapture(detail: IOSShareDetail): string {
  const text = (detail.text || '').trim();
  const url = (detail.url || '').trim();
  if (text && url && !text.includes(url)) return `${text}\n${url}`;
  return text || url;
}

let aiRequestSeq = 0;

/**
 * Streams an on-device Apple Intelligence (FoundationModels) response when available.
 * Returns a cancel/cleanup function.
 */
export function streamAppleIntelligence(
  prompt: string,
  onChunk: (chunk: string, done: boolean, error?: string) => void,
  win: Window | undefined = typeof window !== 'undefined' ? window : undefined,
): () => void {
  if (!win) {
    onChunk('', true, 'Window unavailable.');
    return () => {};
  }
  const requestId = `ai-${Date.now()}-${++aiRequestSeq}`;
  const onEvent = (e: Event) => {
    const detail = (e as CustomEvent<{ requestId?: string; chunk?: string; done?: boolean; error?: string }>).detail;
    if (!detail || detail.requestId !== requestId) return;
    onChunk(detail.chunk || '', Boolean(detail.done), detail.error);
    if (detail.done) {
      win.removeEventListener('jaeger:ios-ai-chunk', onEvent);
    }
  };
  win.addEventListener('jaeger:ios-ai-chunk', onEvent);
  const posted = postIOSMessage({ type: 'appleIntelligenceStream', requestId, prompt }, win);
  if (!posted) {
    win.removeEventListener('jaeger:ios-ai-chunk', onEvent);
    onChunk('', true, 'Apple Intelligence bridge is only available inside the Jaeger iOS/iPadOS app.');
    return () => {};
  }
  return () => {
    win.removeEventListener('jaeger:ios-ai-chunk', onEvent);
  };
}

export type IOSBridgeListeners = {
  onIntent?: (detail: IOSIntentDetail) => void;
  onShare?: (formattedText: string, raw: IOSShareDetail) => void;
  onNetwork?: (detail: IOSNetworkDetail) => void;
};

export function installIOSBridgeListeners(
  listeners: IOSBridgeListeners,
  win: Window | undefined = typeof window !== 'undefined' ? window : undefined,
): () => void {
  if (!win) return () => {};
  const handleIntent = (e: Event) => {
    const detail = (e as CustomEvent<IOSIntentDetail>).detail;
    if (detail?.action) listeners.onIntent?.(detail);
  };
  const handleShare = (e: Event) => {
    const detail = (e as CustomEvent<IOSShareDetail>).detail;
    if (!detail) return;
    const formatted = formatSharedCapture(detail);
    if (formatted) listeners.onShare?.(formatted, detail);
  };
  const handleNetwork = (e: Event) => {
    const detail = (e as CustomEvent<IOSNetworkDetail>).detail;
    if (detail && typeof detail.online === 'boolean') listeners.onNetwork?.(detail);
  };
  win.addEventListener('jaeger:ios-intent', handleIntent);
  win.addEventListener('jaeger:ios-share', handleShare);
  win.addEventListener('jaeger:ios-network', handleNetwork);
  return () => {
    win.removeEventListener('jaeger:ios-intent', handleIntent);
    win.removeEventListener('jaeger:ios-share', handleShare);
    win.removeEventListener('jaeger:ios-network', handleNetwork);
  };
}
