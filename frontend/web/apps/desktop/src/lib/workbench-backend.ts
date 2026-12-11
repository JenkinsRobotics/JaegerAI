export class WorkbenchRequestError extends Error {
  constructor(message: string, readonly status = 501) {
    super(message)
  }
}

export function unsupported(feature: string): never {
  throw new WorkbenchRequestError(`${feature} is not connected to the Jaeger Gateway yet.`)
}

export function gatewayApi(fetcher: typeof fetch) {
  return async <T>(path: string, method = 'GET', body?: unknown): Promise<T> => {
    const response = await fetcher(path, {
      method,
      credentials: 'same-origin',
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
