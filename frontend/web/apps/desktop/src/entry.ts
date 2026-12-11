/// <reference types="vite/client" />

function reportStartupFailure(error: unknown) {
  console.error('Jaeger failed to start', error)
  const message = document.createElement('p')
  message.setAttribute('role', 'alert')
  message.textContent = 'Jaeger could not start. Reload this page to try again.'
  document.getElementById('root')?.replaceChildren(message)
}

void Promise.all([import('./lib/workbench-gateway'), import('./lib/ui-preferences/boot')])
  .then(([gateway, boot]) => {
    gateway.installWorkbenchGateway()
    return boot.bootRenderer(() => import('./main'))
  })
  .catch(reportStartupFailure)
