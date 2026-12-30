import type { CompanyDetail, Run, Workspace } from '../types'

const reasons: Record<number, string> = {
  403: 'Enter a valid reviewer code.',
  404: 'This record could not be found.',
  422: 'Check the request and try again.',
  429: 'Too many attempts. Wait a minute before trying again.',
  502: 'GitHub could not confirm the request. Check run history before trying again.',
  503: 'The service is unavailable. Please try again shortly.',
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

// A fresh read can recover a cold start. A dispatch must never retry automatically.
export const assessmentRead = {
  refetchOnReconnect: 'always' as const,
  retry: (failures: number, error: Error) =>
    failures < 1 && error instanceof ApiError && [0, 502, 503, 504].includes(error.status),
}

async function send<T>(path: string, signal?: AbortSignal, code?: string): Promise<T> {
  const timeout = AbortSignal.timeout(25_000)
  const action = code !== undefined
  let response: Response
  try {
    response = await fetch(path, {
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
      credentials: 'same-origin',
      redirect: 'error',
      ...(action && {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code }),
      }),
    })
  } catch {
    throw new ApiError(
      0,
      path === '/runs'
        ? 'Could not confirm dispatch. Check run history before trying again.'
        : 'Could not connect to Scout. Check your connection and try again.',
    )
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const message =
      typeof data?.detail === 'string' && response.status !== 422
        ? data.detail
        : (reasons[response.status] ?? 'Could not complete this request.')
    throw new ApiError(response.status, message)
  }
  if (!data || typeof data !== 'object') throw new ApiError(502, 'Unexpected service response.')
  return data as T
}

export const api = {
  companies: (signal: AbortSignal) => send<Workspace>('/companies', signal),
  company: (id: string, signal: AbortSignal) =>
    send<CompanyDetail>('/companies/' + encodeURIComponent(id), signal),
  run: (id: string, signal: AbortSignal) => send<Run>('/runs/' + encodeURIComponent(id), signal),
  health: (signal: AbortSignal) => send<{ status: string; revision: string }>('/health', signal),
  start: (code: string) => send<Run>('/runs', undefined, code),
  sheet: async (code: string) => {
    const { url } = await send<{ url: string }>('/sheet', undefined, code)
    if (
      !/^https:\/\/docs\.google\.com\/spreadsheets\/d\/[A-Za-z0-9_-]+\/edit(?:[?#].*)?$/.test(url)
    ) {
      throw new ApiError(502, 'No valid Google Sheet link was returned.')
    }
    return url
  },
}
