import { rebaseWrite } from '../../../shared/src/ui-preferences-merge'
import type { Fields } from './workbench-backend'

const settingsKey = 'jaeger.workbench.ui-preferences'

export function savePreferences(method: string, body: Fields) {
  const current = JSON.parse(localStorage.getItem(settingsKey) || '{"revision":0,"values":{}}') as {
    revision: number; values: Record<string, string | null>
  }
  if (method !== 'GET') {
    const values = (body.values ?? body.patch ?? {}) as Fields
    for (const [key, value] of Object.entries(values)) {
      if (key.length <= 160 && !['__proto__', 'prototype', 'constructor'].includes(key) && (typeof value === 'string' || value === null)) {
        if (body.seed && Object.hasOwn(current.values, key)) continue
        const bases = body.bases as Fields | undefined
        const base = bases?.[key]
        current.values[key] = typeof base === 'string' || base === null
          ? rebaseWrite(base, current.values[key] ?? null, value) : value
      }
    }
    current.revision += 1
    localStorage.setItem(settingsKey, JSON.stringify(current))
  }
  return { exists: true, ...current, generation: 'jaeger-browser' }
}

const offlineKey = 'jaeger.workbench.offline-only'

export function readOfflineOnly(): boolean {
  // An unreadable preference cannot authorize sending a prompt to a cloud model.
  const value = savePreferences('GET', {}).values[offlineKey]
  if (value === undefined || value === 'false') return false
  if (value === 'true') return true
  throw new Error('Offline preference unavailable. Check Settings → System before sending.')
}

export function setOfflineOnly(enabled: boolean) {
  savePreferences('PATCH', { values: { [offlineKey]: String(enabled) } })
  window.dispatchEvent(new Event(offlineKey))
}

export function watchOfflineOnly(refresh: () => void) {
  window.addEventListener('storage', refresh)
  window.addEventListener(offlineKey, refresh)
  return () => {
    window.removeEventListener('storage', refresh)
    window.removeEventListener(offlineKey, refresh)
  }
}

export function offlineStatus() {
  try {
    return readOfflineOnly()
  } catch {
    return null
  }
}
