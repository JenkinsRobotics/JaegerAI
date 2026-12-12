/** Only the installed adapter owns the current origin. Saved connections keep their own settings. */
export function usesLocalWorkbench(connectionId?: string | null): boolean {
  return (!connectionId || connectionId === 'local') && typeof window !== 'undefined' &&
    (window as Window & { __JAEGER_WORKBENCH__?: boolean }).__JAEGER_WORKBENCH__ === true
}

export class WorkbenchRequestError extends Error {
  constructor(message: string, readonly status = 501) {
    super(message)
  }
}

export function unsupported(feature: string): never {
  throw new WorkbenchRequestError(`${feature} is not connected to the Jaeger Gateway yet.`)
}

export function gatewayApi(fetcher: typeof fetch) {
  return async <T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> => {
    const response = await fetcher(path, {
      method,
      credentials: 'same-origin',
      ...(signal ? { signal } : {}),
      ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    })
    const data = await response.json().catch(() => null)
    if (!response.ok) {
      throw new WorkbenchRequestError(data?.error || response.statusText || 'The Jaeger Gateway declined the request.', response.status)
    }
    return data as T
  }
}

export type GatewayApi = ReturnType<typeof gatewayApi>
export type Fields = Record<string, unknown>
export const stringField = (value: unknown): string | undefined => typeof value === 'string' ? value : undefined
export const jsonResponse = (data: unknown, status = 200) => Response.json(data, { status })
