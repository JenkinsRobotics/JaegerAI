import { installBrowserDesktopBridge } from './browser-desktop-bridge'
import { installBrowserViewport } from './browser-viewport'

if (typeof window !== 'undefined' && installBrowserDesktopBridge()) {
  const bridge = window.jaegerDesktop
  if (bridge) {
    // Enable local-models menu row & present serving loopback as "This device"
    ;(bridge as unknown as { localModelsEnabled?: boolean }).localModelsEnabled = true
    const baseGetConnection = bridge.getConnection?.bind(bridge)
    if (baseGetConnection) {
      bridge.getConnection = async (profile?: null | string) => {
        const conn = await baseGetConnection(profile)
        return { ...conn, mode: 'local' as const, remoteHost: '' }
      }
    }
    const baseGetConnectionFor = bridge.getConnectionFor?.bind(bridge)
    if (baseGetConnectionFor) {
      bridge.getConnectionFor = async payload => {
        const conn = await baseGetConnectionFor(payload)
        return { ...conn, mode: 'local' as const, remoteHost: '' }
      }
    }
  }
  installBrowserViewport()
}
