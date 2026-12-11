import { openExternalLink } from '@/lib/external-link'
import { isJaegerPreview } from '@/lib/is-jaeger-preview'
import { showUnavailableJaegerService } from '@/store/free-tier-sign-in'

const CONNECTORS_PATH = '/connectors'

const UNAVAILABLE_MESSAGE =
  'The Jaeger connector management portal isn’t connected yet. You can still browse Connections in the workspace.'

export async function openConnectorsAdmin(): Promise<void> {
  if (isJaegerPreview()) {
    showUnavailableJaegerService(UNAVAILABLE_MESSAGE)
    return
  }

  try {
    const status = await window.jaegerDesktop?.cloud?.status()
    const base = status?.portalBaseUrl?.trim()
    if (base) {
      const url = new URL(CONNECTORS_PATH, base)
      if (url.protocol === 'https:' || url.protocol === 'http:') {
        openExternalLink(url.toString())
        return
      }
    }
  } catch {
    // An unavailable connection and a malformed portal URL use the same dialog.
  }

  showUnavailableJaegerService(UNAVAILABLE_MESSAGE)
}
