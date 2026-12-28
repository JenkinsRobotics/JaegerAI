// Focused chat control: choose the working folder with the native macOS project picker
// (window.webkit.messageHandlers.jaegerProject) when the Mac app exposes it.
// Hidden in browsers where the native handler is absent. Workspace changes go through gateway.footer.

import { useEffect, useState } from 'react';
import { FolderSearch } from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import { isNativeProjectPickerAvailable, pickNativeProjectPaths } from '../shell/macMenuBridge.ts';

export function NativeProjectPick({
  gateway,
  sessionId,
  offline,
}: {
  gateway: Gateway;
  sessionId: string | null;
  offline: boolean;
}) {
  const [available, setAvailable] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');

  useEffect(() => {
    setAvailable(isNativeProjectPickerAvailable());
  }, []);

  if (!available) return null;

  const choose = async () => {
    if (busy || offline) return;
    setBusy(true);
    setNotice('');
    try {
      const paths = await pickNativeProjectPaths({ multiple: false });
      const chosen = paths[0];
      if (!chosen) return;
      if (!gateway.footer?.change) {
        setNotice('Workspace change is not connected.');
        return;
      }
      await gateway.footer.change(sessionId, chosen);
      setNotice(chosen);
    } catch (e) {
      setNotice(e instanceof Error && e.message ? e.message : 'Could not change the working folder.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <button
      type="button"
      className="nx-wt-pill"
      disabled={busy || offline}
      title={notice || 'Choose working folder with the macOS project picker'}
      aria-label="Choose working folder"
      onClick={() => void choose()}
    >
      <FolderSearch size={13} strokeWidth={1.8} aria-hidden="true" />
      <span className="nx-wt-pill-text">{busy ? 'Choosing…' : 'Choose folder'}</span>
    </button>
  );
}
