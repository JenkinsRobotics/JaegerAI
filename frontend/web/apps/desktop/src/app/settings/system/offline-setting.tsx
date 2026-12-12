import { useState, useSyncExternalStore } from 'react'

import { offlineStatus, setOfflineOnly, watchOfflineOnly } from '@/lib/workbench-preferences'

export function OfflineSetting() {
  const enabled = useSyncExternalStore(watchOfflineOnly, offlineStatus, () => false)
  const [error, setError] = useState(false)

  function change(value: boolean) {
    try {
      setOfflineOnly(value)
      setError(false)
    } catch {
      setError(true)
    }
  }

  return (
    <div className="grid gap-2 text-sm">
      <label className="flex items-center gap-2 font-semibold">
        <input checked={enabled === true} onChange={event => change(event.currentTarget.checked)} type="checkbox" />
        Offline only
      </label>
      <p className="text-(--ui-text-secondary)">
        Applies to each new turn sent from this local workbench until turned off. Requires a local model.
        Sandboxed tools cannot access the network, including localhost. A local model server can still proxy requests.
        Active turns, background jobs and remote connections keep their own settings.
      </p>
      {error && <p role="alert">Could not save this choice. The previous setting still applies.</p>}
      {enabled === null && <p role="alert">Local chat is blocked until this preference can be read.</p>}
    </div>
  )
}
