/// <reference types="vite/client" />

function reportStartupFailure(error: unknown) {
  console.error('Jaeger failed to start', error)
  const message = document.createElement('p')
  message.setAttribute('role', 'alert')
  message.textContent = 'Jaeger could not start. Reload this page to try again.'
  document.getElementById('root')?.replaceChildren(message)
}

if (import.meta.env.VITE_JAEGER_PREVIEW === '1') {
  void Promise.all([
    import('./lib/jaeger-cleanroom-server'),
    import('./lib/ui-preferences/boot')
  ]).then(([preview, boot]) => {
    preview.installJaegerCleanroomServer()
    return boot.bootRenderer(() => import('./main'))
  }).catch(async error => {
    const { showBootFailure } = await import('./lib/boot-failure')
    showBootFailure(error)
  }).catch(reportStartupFailure)
} else {
  void import('./live/root').then(({ mountLive }) => mountLive()).catch(reportStartupFailure)
}
