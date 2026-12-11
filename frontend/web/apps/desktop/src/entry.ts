// Renderer entry. The whole app (every store that reads localStorage when its
// module evaluates) enters through the dynamic import below, so nothing can
// read a shared preference before this machine's store hydrated it (#145213),
// in the production chunk graph and in dev's unbundled ESM alike. Keep this
// file's static imports free of app modules.
import { installJaegerCleanroomServer } from './lib/jaeger-cleanroom-server'
import { showBootFailure } from './lib/boot-failure'
import { bootRenderer } from './lib/ui-preferences/boot'

installJaegerCleanroomServer(import.meta.env.VITE_JAEGER_GATEWAY_CHAT === '1')
void bootRenderer(() => import('./main')).catch(showBootFailure)
/// <reference types="vite/client" />

