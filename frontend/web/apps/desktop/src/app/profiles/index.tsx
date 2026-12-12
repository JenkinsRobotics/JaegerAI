import { Suspense } from 'react'

import { lazyView } from '@/lib/lazy-view'

import { AgentsFrameFallback } from '../overlays/page-frame-fallback'

interface ProfilesViewProps {
  onClose: () => void
}

const AgentDirectory = lazyView(async () => (await import('../agent-settings/directory')).AgentDirectory)

/** The rail warms this chunk too, so Agents paints without a second Suspense wait. */
export const preloadAgentDirectory = AgentDirectory.preload

export function ProfilesView({ onClose }: ProfilesViewProps) {
  return (
    <Suspense fallback={<AgentsFrameFallback onClose={onClose} />}>
      <AgentDirectory onClose={onClose} />
    </Suspense>
  )
}
