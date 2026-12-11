import { openExternalLink } from '@/lib/external-link'
import { isJaegerPreview } from '@/lib/is-jaeger-preview'
import { showUnavailableJaegerService } from '@/store/free-tier-sign-in'

// Optional-arg convenience over the canonical opener — the billing rows pass
// possibly-undefined URLs straight through from their view models.
export function openExternal(url?: string) {
  if (isJaegerPreview() || !url) {
    showUnavailableJaegerService(
      'The Jaeger billing portal isn’t connected yet. Plans, credits, and payments can be managed here once the portal is available.'
    )
    return
  }
  openExternalLink(url)
}

// Strip a trailing Unicode arrow (`↗`) from labels that render beside an
// `<ExternalLink />` icon so the button never shows two arrows side by side.
export function externalActionLabel(label: string): string {
  return label.replace(/\s*↗\s*$/, '')
}
