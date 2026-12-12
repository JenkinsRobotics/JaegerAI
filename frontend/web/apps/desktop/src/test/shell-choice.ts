import { useStore } from '@nanostores/react'
import { atom, computed } from 'nanostores'

import { providePortalPresentation } from '@/store/shell-presentation'
import * as shell from '../store/shell-variant.ts'

// Vitest only. Shared stores and hooks still have both policy branches under test.
// Explicit fixture choices never persist or change the installed app's single layout.
export const $shellChoice = atom<boolean | null>(null)
export const $portalPreferred = computed($shellChoice, choice => choice ?? shell.$portalPreferred.get())
export const $portalShell = $portalPreferred
providePortalPresentation($portalShell)

export const installShellAttribute = shell.installShellAttribute

export function usePortalShell(): boolean {
  const current = shell.usePortalShell()
  return useStore($shellChoice) ?? current
}

export function setPortalPreferred(enabled: boolean): void {
  $shellChoice.set(enabled)
}
