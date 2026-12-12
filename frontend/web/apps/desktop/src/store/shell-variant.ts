import { atom, type ReadableAtom } from 'nanostores'

import { providePortalPresentation } from './shell-presentation'

export const $portalShell: ReadableAtom<boolean> = atom(true)
export const $portalPreferred = $portalShell

providePortalPresentation($portalShell)

export function usePortalShell(): boolean {
  return true
}

/** Mark the single Jaeger layout before React mounts, including popover surfaces. */
export function installShellAttribute(root: HTMLElement = document.documentElement): () => void {
  root.dataset.shell = 'portal'
  return () => delete root.dataset.shell
}
