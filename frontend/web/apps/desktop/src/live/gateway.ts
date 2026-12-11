import { QueryClient } from '@tanstack/react-query'
import { JaegerGatewayChat, type ChatGatewayEvent } from '../lib/jaeger-gateway-chat'

export const query = new QueryClient({ defaultOptions: { queries: { retry: false } } })
const listeners = new Set<(event: ChatGatewayEvent) => void>()
export const gateway = new JaegerGatewayChat(
  WebSocket,
  event => {
    for (const listener of listeners) listener(event)
    if (event.event === 'session.updated') void query.invalidateQueries({ queryKey: ['sessions'] })
  },
  () => {
    void query.invalidateQueries({ queryKey: ['session'] })
    void query.invalidateQueries({ queryKey: ['sessions'] })
  }
)

export function listen(listener: (event: ChatGatewayEvent) => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}
