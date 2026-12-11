import { Component, lazy, Suspense } from 'react'
import type { ComponentType, ReactNode } from 'react'
import type { ExtensionState } from '../lib/jaeger-gateway-contract.generated'

type ExtensionContribution = { id: string; label: string; Panel: ComponentType }

const contributions: readonly ExtensionContribution[] = [
  { id: 'kanban', label: 'Work Board', Panel: lazy(() => import('../plugins/kanban/live-panel')) },
]

export function enabledExtensions(states: readonly ExtensionState[]) {
  const ids = new Set(states.filter(state => state.installed && state.enabled).map(state => state.id))
  return contributions.filter(contribution => ids.has(contribution.id))
}

class ExtensionBoundary extends Component<{ children: ReactNode; label: string }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  render() {
    if (this.state.failed) return <p role="alert">{this.props.label} could not open. Reload Jaeger to try again.</p>
    return this.props.children
  }
}

export function ExtensionSlot({ contribution }: { contribution: ExtensionContribution }) {
  const { Panel, label } = contribution
  return <ExtensionBoundary key={contribution.id} label={label}>
    <Suspense fallback={<p role="status">Loading {label}…</p>}><Panel /></Suspense>
  </ExtensionBoundary>
}
