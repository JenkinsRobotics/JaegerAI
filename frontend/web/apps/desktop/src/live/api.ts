import { useQuery } from '@tanstack/react-query'

export async function api<T>(path: string, options?: {method: 'POST' | 'PUT' | 'DELETE'; body?: unknown}): Promise<T> {
  if (!path.startsWith('/v1/')) throw new Error('Invalid Gateway endpoint.')
  const response = await fetch(path, {
    method: options?.method,
    body: options?.body === undefined ? undefined : JSON.stringify(options.body),
    headers: options?.body === undefined ? undefined : { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    signal: AbortSignal.timeout(15000)
  })
  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new Error(`Gateway endpoint ${path} did not return JSON (HTTP ${response.status}).`)
  }
  const data = await response.json()
  if (!response.ok || data?.ok === false) {
    throw new Error(typeof data?.error === 'string' ? data.error : `Gateway request failed (HTTP ${response.status}).`)
  }
  return data as T
}

export function useGateway<T>(path: string, interval?: number) {
  return useQuery({
    queryKey: [path],
    queryFn: () => api<T>(path),
    refetchInterval: interval,
    retry: false
  })
}

export const errorMessage = (error: unknown) => error instanceof Error ? error.message : String(error)
