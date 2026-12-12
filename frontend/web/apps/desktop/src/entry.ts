/// <reference types="vite/client" />

function reportStartupFailure(error: unknown) {
  console.error('Jaeger failed to start', error)
  const message = document.createElement('p')
  message.setAttribute('role', 'alert')
  message.textContent = 'Jaeger could not start. Reload this page to try again.'
  const reload = document.createElement('button')
  reload.type = 'button'
  reload.textContent = 'Reload'
  reload.addEventListener('click', () => location.reload())
  document.getElementById('root')?.replaceChildren(message, reload)
}

void Promise.all([import('./lib/workbench-gateway'), import('./lib/ui-preferences/boot'), import('./lib/query-client')])
  .then(([gateway, boot, { queryClient }]) => {
    gateway.installWorkbenchGateway(queryClient)
    return boot.bootRenderer(() => import('./main'))
  })
  .catch(reportStartupFailure)
