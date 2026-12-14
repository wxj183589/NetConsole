export interface HealthResponse {
  status: string
  version: string
  product_version?: string
  build_number?: number
  file_version?: string
  published?: boolean
  build_id: string
  backend_commit?: string
  frontend_commit?: string
  commit_sha_short?: string
  edition?: string
  packaged_dirty?: boolean
  build_timestamp?: string
  data_root?: string
  data_environment?: string
  data_environment_label?: string
  production_write_allowed?: boolean
  production_write_warning?: boolean
  performance_mode?: string
  unattended_status?: string
  unattended_ready?: boolean
  unattended_error?: string
  history_status?: string
  history_pending?: number
  history_error?: string
  history_oldest_pending_age_seconds?: number
  history_pressure?: string
  history_last_drain_elapsed_ms?: number
  history_last_drain_written?: number
  history_budget_overrun?: boolean
}

import {
  getRuntimeConfig,
  refreshPlatformRuntimeConfig,
  resolveApiUrl,
  resolveFrontendAssetUrl,
} from '../platform/runtime'
import {
  parseRendererBuildMetadata,
  type RendererBuildMetadata,
} from '../platform/buildIdentity'
import { t } from '../i18n/runtime'
import { reportApiPerformance } from '../platform/performanceProfiling'
import {
  beginMeshHttpTrace,
  completeMeshHttpTrace,
  failMeshHttpTrace,
  recordMeshHttpPayload,
} from './meshHttpTrace'

export type RendererBuildMeta = RendererBuildMetadata

const DESKTOP_SESSION_HEADER = 'X-NetConsole-Session'
const DEFAULT_QUERY_TIMEOUT_MS = 15_000
const QUERY_MAX_ATTEMPTS = 2
const QUERY_RETRY_BASE_DELAY_MS = 150
const RETRYABLE_QUERY_STATUSES = new Set([502, 503, 504])
const inflightQueryRequests = new Map<string, Promise<unknown>>()

export interface ApiRequestOptions extends RequestInit {
  /** Only heavy read-only queries may opt into a longer client-side timeout. */
  queryTimeoutMs?: number
  /** Set to false to supersede a matching shared GET/HEAD and bypass in-flight sharing. */
  coalesce?: boolean
}

export class ApiRequestError extends Error {
  constructor(message: string, readonly status: number, readonly code = '', readonly details: Record<string, unknown> = {}) {
    super(message)
    this.name = 'ApiRequestError'
  }
}

export interface ApiErrorDetail {
  path: string
  code: string
  status: number
  requestId: string
  message: string
  originalMessage: string
}

export function apiErrorDetail(reason: unknown, fallbackPath = ''): ApiErrorDetail {
  if (reason instanceof ApiRequestError) {
    const path = String(reason.details.path || fallbackPath)
    const originalMessage = String(
      reason.details.original_message
      || reason.details.network_error
      || reason.details.response_error
      || reason.message,
    )
    return {
      path,
      code: reason.code || 'HTTP_ERROR',
      status: reason.status,
      requestId: String(reason.details.request_id || ''),
      message: reason.message,
      originalMessage,
    }
  }
  const message = reason instanceof Error ? reason.message : String(reason || '未知错误')
  return {
    path: fallbackPath,
    code: 'UNEXPECTED_ERROR',
    status: 0,
    requestId: '',
    message,
    originalMessage: message,
  }
}

async function readJsonResponse<T>(
  response: Response,
  path: string,
  errorCode: 'HTTP_ERROR' | 'INVALID_JSON_RESPONSE',
): Promise<T> {
  if (typeof response.text !== 'function') {
    try {
      return await response.json() as T
    } catch (cause) {
      throw new ApiRequestError(
        response.ok
          ? t('api.backend_incomplete', 'Backend 返回内容不完整，请重试。')
          : `${t('api.request_failed', '请求失败')} (${response.status})`,
        response.status,
        response.ok ? errorCode : 'HTTP_ERROR',
        {
          path,
          response_error: cause instanceof Error ? cause.message : String(cause),
        },
      )
    }
  }
  let text: string
  try {
    text = await response.text()
  } catch (cause) {
    if (!(cause instanceof Error && cause.name === 'AbortError')) {
      console.error('API_RESPONSE_BODY_FAILED', {
        path,
        status: response.status,
        error: cause instanceof Error ? cause.message : String(cause),
      })
    }
    throw new ApiRequestError(
      t('api.backend_body_interrupted', 'Backend 返回内容读取中断，请重试。'),
      response.status,
      'RESPONSE_BODY_FAILED',
      {
        path,
        original_message: cause instanceof Error ? cause.message : String(cause),
      },
    )
  }
  try {
    return JSON.parse(text) as T
  } catch {
    throw new ApiRequestError(
      response.ok
        ? t('api.backend_incomplete', 'Backend 返回内容不完整，请重试。')
        : `${t('api.request_failed', '请求失败')} (${response.status})`,
      response.status,
      errorCode,
      {
        path,
        original_message: response.ok
          ? 'Backend 返回内容不是有效 JSON'
          : `HTTP ${response.status} 响应不是有效 JSON`,
      },
    )
  }
}

function requestAbortedError(path: string): ApiRequestError {
  const aborted = new ApiRequestError(
    t('api.request_cancelled', '请求已取消'),
    0,
    'REQUEST_ABORTED',
    { path },
  )
  aborted.name = 'AbortError'
  return aborted
}

function requestTimeoutError(path: string, timeoutMs: number): ApiRequestError {
  return new ApiRequestError(
    t('api.request_timeout', '请求超时，请重试。'),
    0,
    'REQUEST_TIMEOUT',
    {
      path,
      timeout_ms: timeoutMs,
      original_message: `Request timed out after ${timeoutMs}ms`,
    },
  )
}

function networkRequestError(path: string, cause: unknown): ApiRequestError {
  const networkMessage = cause instanceof Error ? cause.message : String(cause)
  const code = /backend restart|process exited/i.test(networkMessage)
    ? 'BACKEND_RESTARTED'
    : /timeout|timed out/i.test(networkMessage)
    ? 'RAW_QUERY_TIMEOUT'
    : /connection reset|econnreset|socket hang up/i.test(networkMessage)
    ? 'CONNECTION_RESET'
    : 'BACKEND_CONNECTION_INTERRUPTED'
  return new ApiRequestError(
    t('api.backend_connection_interrupted', 'Backend 连接中断，请重试。'),
    0,
    code,
    {
      path,
      network_error: networkMessage,
    },
  )
}

async function fetchWithQueryTimeout<T>(
  url: string,
  path: string,
  options: ApiRequestOptions,
  queryRequest: boolean,
  consume: (response: Response) => Promise<T>,
): Promise<T> {
  const timeoutMs = queryRequest
    ? normalizeQueryTimeout(options.queryTimeoutMs)
    : undefined
  const {
    queryTimeoutMs: _queryTimeoutMs,
    coalesce: _coalesce,
    ...fetchOptions
  } = options
  const externalSignal = fetchOptions.signal
  if (externalSignal?.aborted) throw requestAbortedError(path)

  const controller = new AbortController()
  let timedOut = false
  const abortFromCaller = () => controller.abort(externalSignal?.reason)
  externalSignal?.addEventListener('abort', abortFromCaller, { once: true })
  const timeoutId = queryRequest
    ? setTimeout(() => {
        timedOut = true
        controller.abort()
      }, timeoutMs ?? DEFAULT_QUERY_TIMEOUT_MS)
    : undefined

  try {
    const response = await fetch(url, {
      ...fetchOptions,
      signal: controller.signal,
    })
    const result = await consume(response)
    if (controller.signal.aborted) throw requestAbortedError(path)
    return result
  } catch (cause) {
    if (externalSignal?.aborted) throw requestAbortedError(path)
    if (timedOut) throw requestTimeoutError(path, timeoutMs ?? DEFAULT_QUERY_TIMEOUT_MS)
    if (cause instanceof ApiRequestError) throw cause
    if (cause instanceof Error && cause.name === 'AbortError') throw requestAbortedError(path)
    throw networkRequestError(path, cause)
  } finally {
    if (timeoutId !== undefined) clearTimeout(timeoutId)
    externalSignal?.removeEventListener('abort', abortFromCaller)
  }
}

function normalizeQueryTimeout(value: number | undefined): number {
  if (value === undefined || !Number.isFinite(value) || value <= 0) return DEFAULT_QUERY_TIMEOUT_MS
  return Math.max(1, Math.round(value))
}

function isRetryableQueryError(reason: unknown): boolean {
  return (
    reason instanceof ApiRequestError
    && ['CONNECTION_RESET', 'BACKEND_CONNECTION_INTERRUPTED', 'BACKEND_RESTARTED'].includes(reason.code)
  )
}

async function prepareQueryRetry(
  path: string,
  attempt: number,
  reason: string,
  signal?: AbortSignal | null,
): Promise<void> {
  if (getRuntimeConfig().hostType === 'electron') {
    await refreshPlatformRuntimeConfig(reason)
  }
  await waitForQueryRetry(path, attempt, signal)
}

function waitForQueryRetry(path: string, attempt: number, signal?: AbortSignal | null): Promise<void> {
  if (signal?.aborted) return Promise.reject(requestAbortedError(path))
  const delayMs = QUERY_RETRY_BASE_DELAY_MS * (2 ** (attempt - 1))
  return new Promise((resolve, reject) => {
    const timeoutId = setTimeout(() => {
      signal?.removeEventListener('abort', abortFromCaller)
      resolve()
    }, delayMs)
    const abortFromCaller = () => {
      clearTimeout(timeoutId)
      signal?.removeEventListener('abort', abortFromCaller)
      reject(requestAbortedError(path))
    }
    signal?.addEventListener('abort', abortFromCaller, { once: true })
  })
}

async function apiRequestInternal<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const profileStartedAt = performance.now()
  const baseHeaders = new Headers(options.headers)
  const formData = typeof FormData !== 'undefined' && options.body instanceof FormData
  if (!formData && !baseHeaders.has('Content-Type')) baseHeaders.set('Content-Type', 'application/json')
  const method = (options.method || 'GET').toUpperCase()
  const queryRequest = method === 'GET' || method === 'HEAD'
  const attempts = queryRequest ? QUERY_MAX_ATTEMPTS : 1

  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const runtime = getRuntimeConfig()
    const headers = new Headers(baseHeaders)
    if (runtime.apiToken) headers.set(DESKTOP_SESSION_HEADER, runtime.apiToken)
    const requestOptions: RequestInit = {
      ...options,
      headers,
      credentials: options.credentials ?? (runtime.hostType === 'electron' ? 'include' : 'same-origin'),
    }
    const url = resolveApiUrl(path)
    const meshTrace = beginMeshHttpTrace(path, method, attempt)
    try {
      const result = await fetchWithQueryTimeout(url, path, requestOptions, queryRequest, async (response) => {
        completeMeshHttpTrace(meshTrace, response)
        const retryStatus = attempt < attempts && RETRYABLE_QUERY_STATUSES.has(response.status) ? response.status : 0
        const value = await consumeApiResponse<T>(response, path, method, profileStartedAt, meshTrace)
        return { retryStatus, value }
      })
      if (!result.retryStatus) return unwrapApiResponse(result.value)
      try {
        await waitForQueryRetry(path, attempt, options.signal)
      } catch {
        if (options.signal?.aborted) throw requestAbortedError(path)
        return unwrapApiResponse(result.value)
      }
    } catch (reason) {
      failMeshHttpTrace(meshTrace, reason)
      if (
        queryRequest
        && attempt < attempts
        && isRetryableQueryError(reason)
      ) {
        try {
          const retryReason = reason instanceof ApiRequestError ? reason.code : 'network_interrupted'
          await prepareQueryRetry(path, attempt, retryReason, options.signal)
        } catch {
          if (options.signal?.aborted) throw requestAbortedError(path)
          throw reason
        }
        continue
      }
      if (reason instanceof ApiRequestError && !['REQUEST_ABORTED', 'REQUEST_TIMEOUT'].includes(reason.code)) {
        console.error('API_REQUEST_NETWORK_FAILED', {
          path,
          error: String(reason.details.network_error || reason.details.original_message || reason.message),
        })
      }
      throw reason
    }
  }
  throw networkRequestError(path, 'Request failed without a response')
}

type ApiResponse<T> = { data: T } | { error: ApiRequestError }

function unwrapApiResponse<T>(result: ApiResponse<T>): T {
  if ('error' in result) throw result.error
  return result.data
}

async function consumeApiResponse<T>(
  response: Response,
  path: string,
  method: string,
  profileStartedAt: number,
  meshTrace: ReturnType<typeof beginMeshHttpTrace>,
): Promise<ApiResponse<T>> {
  if (!response.ok) {
    let message = `${t('api.request_failed', '请求失败')} (${response.status})`
    let code = ''
    let details: Record<string, unknown> = {}
    if (method !== 'HEAD') {
      try {
        const body = await readJsonResponse<{
          detail?: string | { code?: string; message?: string; details?: Record<string, unknown> }
          error?: { code?: string; message?: string; details?: Record<string, unknown> }
        }>(response, path, 'HTTP_ERROR')
        const detail = typeof body.detail === 'string' ? null : body.detail
        message = typeof body.detail === 'string' ? body.detail : detail?.message || body.error?.message || message
        code = detail?.code || body.error?.code || ''
        details = detail?.details || body.error?.details || {}
      } catch (reason) {
        if (reason instanceof ApiRequestError) {
          message = reason.message
          code = reason.code
          details = reason.details
        }
      }
    }
    return { error: new ApiRequestError(message, response.status, code || 'HTTP_ERROR', {
      ...details,
      path: details.path || path,
      request_id: details.request_id || response.headers?.get?.('X-Request-ID') || '',
      original_message: details.original_message || message,
    }) }
  }
  if (method === 'HEAD' || response.status === 204) {
    reportApiPerformance({
      path,
      method,
      totalMs: performance.now() - profileStartedAt,
      requestId: response.headers?.get?.('X-Request-ID') || '',
      serverTiming: response.headers?.get?.('Server-Timing') || '',
    })
    return { data: undefined as T }
  }
  const payload = await readJsonResponse<T>(response, path, 'INVALID_JSON_RESPONSE')
  recordMeshHttpPayload(meshTrace, payload)
  reportApiPerformance({
    path,
    method,
    totalMs: performance.now() - profileStartedAt,
    requestId: response.headers?.get?.('X-Request-ID') || '',
    serverTiming: response.headers?.get?.('Server-Timing') || '',
  })
  return { data: payload }
}

export function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const method = (options.method || 'GET').toUpperCase()
  const queryRequest = method === 'GET' || method === 'HEAD'
  // RequestInit fields such as headers or credentials can change the response.
  const hasCustomFetchOptions = Object.keys(options).some(key => !['method', 'queryTimeoutMs', 'coalesce'].includes(key))
  if (!queryRequest || hasCustomFetchOptions) {
    return apiRequestInternal<T>(path, options)
  }
  const runtime = getRuntimeConfig()
  const key = JSON.stringify([method, resolveApiUrl(path), runtime.apiToken, normalizeQueryTimeout(options.queryTimeoutMs)])
  if (options.coalesce === false) {
    inflightQueryRequests.delete(key)
    return apiRequestInternal<T>(path, options)
  }
  const existing = inflightQueryRequests.get(key)
  if (existing) return existing as Promise<T>
  const request = apiRequestInternal<T>(path, options)
  inflightQueryRequests.set(key, request)
  const clear = () => {
    if (inflightQueryRequests.get(key) === request) inflightQueryRequests.delete(key)
  }
  void request.then(clear, clear)
  return request
}

export function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return apiRequest<HealthResponse>('/api/health', signal ? { signal } : undefined)
}

export async function getRendererBuildMeta(): Promise<RendererBuildMeta> {
  const response = await fetch(resolveFrontendAssetUrl('/desktop-renderer-build-meta.json'), { cache: 'no-store' })
  if (!response.ok) throw new Error(`前端构建元数据不可用 (${response.status})`)
  return parseRendererBuildMetadata(await response.json())
}
