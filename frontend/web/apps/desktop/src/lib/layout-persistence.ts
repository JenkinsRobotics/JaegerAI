import { atom, type WritableAtom } from 'nanostores'

import type { InterfaceMode } from '@/store/interface-mode'

import { type Codec, Codecs } from './persisted'
import { readKey, writeKey } from './storage'

interface LayoutEntry {
  capture(): void
  restore(): void
}

export interface LayoutScope {
  mode: InterfaceMode
}

export const LAYOUT_KEYS = {
  floating: 'hermes.desktop.floatingPanes.v1',
  tree: 'hermes.desktop.layoutTree.v2',
  preset: 'hermes.desktop.layoutPreset.active',
  panes: 'hermes.desktop.paneStates.v1',
  dismissed: 'hermes.desktop.dismissedPanes.v1',
  shares: 'hermes.desktop.paneShare.v1',
  sharePartners: 'hermes.desktop.paneSharePartners.v1',
  hiddenTabs: 'hermes.desktop.hiddenStripTabs.v1',
  placed: 'hermes.desktop.userPlacedPanes.v1',
  flipped: 'hermes.desktop.panesFlipped',
  collapsed: 'hermes.desktop.collapsedTreeSides.v1'
} as const

const scopeId = (scope: LayoutScope) => scope.mode === 'simple' ? '.portal.simple' : '.portal'

/** Layout state switches as a unit: changing scope must not edit either tree while the other
 *  stores are still loading. Each scope reads and writes only its own keys. */
export function createLayoutPersistence(initial: LayoutScope, persistent: boolean) {
  const entries: LayoutEntry[] = []
  const snapshots = new Set<string>()
  // Manual atoms changed in memory but not yet written (a resize mid-gesture).
  const unsaved = new Set<string>()
  const listeners = new Set<() => void>()
  let scope = initial
  let restoring = false
  let held = false

  const keyFor = (key: string) => `${key}${scopeId(scope)}`

  function write(key: string, raw: null | string) {
    if (!restoring) {
      unsaved.delete(key)
      snapshots.add(keyFor(key))

      if (persistent && !held) {
        writeKey(keyFor(key), raw)
      }
    }
  }

  function scopedAtom<T>(
    key: string,
    fallback: () => T,
    codec: Codec<T> = Codecs.json<T>(),
    manual = false
  ): WritableAtom<T> {
    const memory = new Map<string, T>()

    const load = (): T => {
      if (memory.has(scopeId(scope))) {
        return memory.get(scopeId(scope))!
      }

      const raw = persistent ? readKey(keyFor(key)) : null

      if (raw !== null) {
        try {
          const value = codec.decode(raw)
          snapshots.add(keyFor(key))

          return value
        } catch {
          // Invalid storage falls back only within this scope.
        }
      }

      return fallback()
    }

    const $value = atom<T>(load())

    $value.listen(value => {
      if (!manual) {
        write(key, codec.encode(value))
      } else if (!restoring) {
        unsaved.add(key)
      }
    })

    entries.push({
      // Writes only what this window changed and has not saved yet. A scope switch driven by
      // another window's storage event must never write this window's values over that window's.
      capture() {
        const value = $value.get()
        memory.set(scopeId(scope), value)

        if (unsaved.has(key)) {
          write(key, codec.encode(value))
        }
      },
      restore() {
        $value.set(load())
      }
    })

    return $value
  }

  return {
    atom: scopedAtom,
    get mode() {
      return scope.mode
    },
    get scope(): LayoutScope {
      return scope
    },
    get restoring() {
      return restoring
    },
    /** While held, layout changes stay in memory: a borrowed layout (the first-run demo) is never
     *  written over the user's own, and a relaunch opens on the user's layout. */
    hold(next: boolean) {
      held = next
    },
    has(key: string) {
      return snapshots.has(keyFor(key))
    },
    onRestore(listener: () => void) {
      listeners.add(listener)

      return () => void listeners.delete(listener)
    },
    write,
    /** Capture every atom into the current scope, then load `next`'s. `publish` runs between the
     *  two so readers of the scope's inputs see the new value as the new layout loads. */
    change(next: LayoutScope, publish: () => void = () => {}) {
      if (scopeId(scope) === scopeId(next)) {
        return
      }

      entries.forEach(entry => entry.capture())
      scope = next
      restoring = true

      try {
        publish()
        entries.forEach(entry => entry.restore())
        listeners.forEach(listener => listener())
      } finally {
        restoring = false
      }
    }
  }
}
