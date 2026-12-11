/** Pure-browser compatibility types & helpers decoupled from legacy Electron main modules. */

export type ChallengeOutcome = 'done' | 'failed' | 'closed' | 'timeout' | 'refused' | 'error'

export interface MachineProfile {
  ageDays: number | null
  arch: string
  locale: string
  platform: NodeJS.Platform
  release: string
  username: string
}

export interface PresenceSnapshot {
  system: boolean
  idleSeconds: null | number
  locked: boolean
  suspended: boolean
  seq: number
  sampledAt: number
}

export const PREVIEW_GUEST_PARTITION = 'persist:hermes-preview'

export function previewPartitionForProfile(profile: string | null | undefined): string {
  const key = (profile ?? '').trim() || 'default'

  return key === 'default'
    ? PREVIEW_GUEST_PARTITION
    : `${PREVIEW_GUEST_PARTITION}-${encodeURIComponent(key).replace(/%/g, '_')}`
}
