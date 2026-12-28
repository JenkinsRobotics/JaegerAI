// Native macOS WKWebView menu & lifecycle bridge for Nexus.
// Matches the 5-event contract in apps/macos/main.swift and apps/macos/ProjectPicker.swift:
//   1. jaeger:menu         — CustomEvent(cancelable: true, detail: { action: 'new' | 'open', sessionId })
//   2. jaeger:activity     — CustomEvent(cancelable: true, detail: { action, sessionId })
//   3. jaeger:awake        — CustomEvent(cancelable: true, detail: { action, sessionId })
//   4. jaeger:scene-budget — non-cancelable Event after documentElement.dataset.jaegerSceneBudget is set
//   5. jaegerProject       — page -> native window.webkit.messageHandlers.jaegerProject.postMessage({ multiple })
//
// IMPORTANT: Listeners for jaeger:menu, jaeger:activity, and jaeger:awake MUST call
// event.preventDefault() synchronously or macOS retries 24x (6s) and beeps.

export type MacSceneBudget = 'active' | 'low-power' | 'hidden';

export type MacMenuEventDetail = {
  action?: string;
  sessionId?: string;
};

export interface MacMenuBridgeHandlers {
  onNewChat: () => void;
  onOpenSession: (sessionId: string) => void;
  onOpenActivity: () => void;
  onOpenSettings: () => void;
  onSceneBudgetChange?: (budget: MacSceneBudget) => void;
}

export interface MacBridgeTarget {
  addEventListener(type: string, listener: EventListener): void;
  removeEventListener(type: string, listener: EventListener): void;
}

export interface MacBridgeDocument {
  documentElement?: {
    dataset?: Record<string, string | undefined>;
  };
}

export interface NativeProjectWindow {
  webkit?: {
    messageHandlers?: {
      jaegerProject?: {
        postMessage(payload: { multiple: boolean }): Promise<unknown> | unknown;
      };
    };
  };
}

export function normalizeMacSceneBudget(raw: unknown): MacSceneBudget {
  if (raw === 'low-power' || raw === 'hidden' || raw === 'active') return raw;
  return 'active';
}

export function readMacSceneBudget(doc: MacBridgeDocument | undefined = typeof document !== 'undefined' ? document : undefined): MacSceneBudget {
  return normalizeMacSceneBudget(doc?.documentElement?.dataset?.jaegerSceneBudget);
}

export function isNativeProjectPickerAvailable(
  win: NativeProjectWindow | undefined = typeof window !== 'undefined' ? (window as unknown as NativeProjectWindow) : undefined,
): boolean {
  return typeof win?.webkit?.messageHandlers?.jaegerProject?.postMessage === 'function';
}

export async function pickNativeProjectPaths(
  options: { multiple?: boolean } = {},
  win: NativeProjectWindow | undefined = typeof window !== 'undefined' ? (window as unknown as NativeProjectWindow) : undefined,
): Promise<string[]> {
  const handler = win?.webkit?.messageHandlers?.jaegerProject;
  if (!handler || typeof handler.postMessage !== 'function') return [];
  try {
    const result = await handler.postMessage({ multiple: Boolean(options.multiple) });
    if (!Array.isArray(result)) return [];
    return result.filter((item): item is string => typeof item === 'string' && item.trim().length > 0);
  } catch {
    return [];
  }
}

export function installMacMenuBridge(
  handlers: MacMenuBridgeHandlers,
  target: MacBridgeTarget | undefined = typeof window !== 'undefined' ? window : undefined,
  doc: MacBridgeDocument | undefined = typeof document !== 'undefined' ? document : undefined,
): () => void {
  if (!target) return () => {};

  const onMenu: EventListener = (event) => {
    // Must be synchronous so macOS stops its 24x retry loop and does not beep.
    event.preventDefault();
    const detail = ((event as CustomEvent<MacMenuEventDetail>).detail ?? {}) as MacMenuEventDetail;
    const action = typeof detail.action === 'string' ? detail.action.trim().toLowerCase() : '';
    const sessionId = typeof detail.sessionId === 'string' ? detail.sessionId.trim() : '';

    if (action === 'new') {
      handlers.onNewChat();
    } else if (action === 'open' && sessionId) {
      handlers.onOpenSession(sessionId);
    }
  };

  const onActivity: EventListener = (event) => {
    event.preventDefault();
    handlers.onOpenActivity();
  };

  const onAwake: EventListener = (event) => {
    event.preventDefault();
    handlers.onOpenSettings();
  };

  const onSceneBudget: EventListener = () => {
    const budget = readMacSceneBudget(doc);
    handlers.onSceneBudgetChange?.(budget);
  };

  target.addEventListener('jaeger:menu', onMenu);
  target.addEventListener('jaeger:activity', onActivity);
  target.addEventListener('jaeger:awake', onAwake);
  target.addEventListener('jaeger:scene-budget', onSceneBudget);

  // Sync initial scene budget if macOS already wrote dataset before mount.
  if (doc?.documentElement?.dataset?.jaegerSceneBudget) {
    handlers.onSceneBudgetChange?.(readMacSceneBudget(doc));
  }

  return () => {
    target.removeEventListener('jaeger:menu', onMenu);
    target.removeEventListener('jaeger:activity', onActivity);
    target.removeEventListener('jaeger:awake', onAwake);
    target.removeEventListener('jaeger:scene-budget', onSceneBudget);
  };
}


export type NativeTheme = 'dark' | 'light' | 'system';

export interface NativeThemeWindow {
  webkit?: {
    messageHandlers?: {
      jaegerTheme?: {
        postMessage(payload: { theme: NativeTheme }): Promise<unknown> | unknown;
      };
    };
  };
}

/** Tell the macOS shell which Nexus theme is active so ShellChrome can match the window frame. */
export function notifyNativeTheme(
  theme: NativeTheme,
  win: NativeThemeWindow | undefined = typeof window !== 'undefined' ? (window as unknown as NativeThemeWindow) : undefined,
): boolean {
  const handler = win?.webkit?.messageHandlers?.jaegerTheme;
  if (!handler || typeof handler.postMessage !== 'function') return false;
  try {
    void handler.postMessage({ theme });
    return true;
  } catch {
    return false;
  }
}
