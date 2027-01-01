type NativeWindow = { webkit?: { messageHandlers?: { jaegerDeviceActions?: {
  postMessage(draft: string): Promise<unknown>;
} } } };

export function deviceActions(host: NativeWindow = globalThis as NativeWindow) {
  return host.webkit?.messageHandlers?.jaegerDeviceActions;
}

/** Bind the result to the initiating composer's updater, even if focus changes. */
export async function addDeviceInput(draft: string, append: (value: string) => void,
  warn: (message: string) => void, host?: NativeWindow) {
  try {
    const value = await deviceActions(host)?.postMessage(draft);
    if (typeof value === 'string' && value.trim()) append(value);
  } catch (error) {
    warn(error instanceof Error ? error.message : 'Device action unavailable.');
  }
}
