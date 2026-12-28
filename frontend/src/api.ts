export interface Readiness {
  ready: boolean
  database: boolean
  schema: boolean
  worker: boolean
  llm_configured: boolean
}

export interface Dialog {
  id: string
  title: string
  created_at: string
  updated_at: string
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  turn: number
  operation_id: string | null
  created_at: string
}

export interface Operation {
  id: string
  message_id: string
  retry_of: string | null
  correlation_id: string
  model: string | null
  status: 'pending' | 'succeeded' | 'failed'
  error_code: string | null
  input_tokens: number | null
  output_tokens: number | null
  total_tokens: number | null
  duration_ms: number | null
  created_at: string
}

export interface History {
  messages: ChatMessage[]
  operations: Operation[]
  max_chars: number
  max_attempts: number
}

export interface Job {
  id: string
  type: 'demo'
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  attempts: number
  max_attempts: number
  progress: number
  error_code: string | null
  created_at: string
  updated_at: string
  result: { lines: number; words: number } | null
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string, readonly operation?: Operation,
              readonly topicId?: string) {
    super(message)
  }
}

let csrfToken: string | null = null
export function setCsrfToken(token: string | null) { csrfToken = token }

// Only same-origin API paths are accepted. Keep the token in memory.
export async function apiFetch(path: string, options: RequestInit = {}) {
  if (!path.startsWith('/api/')) throw new Error('Invalid API path')
  const headers = new Headers(options.headers)
  const method = (options.method ?? 'GET').toUpperCase()
  if (csrfToken && !['GET', 'HEAD', 'OPTIONS'].includes(method)) headers.set('X-CSRF-Token', csrfToken)
  const response = await fetch(path, { ...options, headers })
  if (response.status === 401 && !path.startsWith('/api/auth/')) {
    setCsrfToken(null)
    window.dispatchEvent(new Event('reader-session-expired'))
  }
  return response
}

export async function api<T>(path: string, options: { method?: string; body?: object; acceptUnavailable?: boolean } = {}): Promise<T> {
  const response = await apiFetch(`/api${path}`, {
    method: options.method ?? 'GET',
    headers: options.body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    cache: 'no-store',
  })
  if (response.status === 204) return undefined as T
  const payload = await response.json().catch(() => undefined)
  if (!response.ok && !(options.acceptUnavailable && response.status === 503 && typeof payload?.database === 'boolean')) {
    throw new ApiError(payload?.error?.message ?? 'Сервер не ответил на запрос.', response.status, payload?.error?.code,
      payload?.error?.operation, payload?.error?.topic_id)
  }
  if (payload === undefined) throw new ApiError('Сервер вернул непонятный ответ.', response.status)
  return payload as T
}

export function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Не удалось связаться с сервером.'
}

export const errorLabels: Record<string, string> = {
  interview_completed: 'Запрос прерван при завершении обсуждения. После открытия можно повторить его.',
  llm_not_configured: 'Укажите ключ и модель OpenAI в локальных настройках.',
  llm_auth: 'OpenAI отклонил учётные данные или доступ к модели.',
  llm_timeout: 'OpenAI не ответил вовремя. Запрос мог быть выполнен.',
  llm_network: 'Ошибка связи с OpenAI. Запрос мог быть выполнен.',
  llm_rate_limit: 'OpenAI сообщил о лимите. Повторите позднее.',
  llm_rejected: 'OpenAI отклонил запрос или не вернул текст ответа.',
  llm_unavailable: 'OpenAI сейчас не смог выполнить запрос.',
  llm_interrupted: 'Запрос прервался. Его выполнение и расход у OpenAI неизвестны.',
  demo_failure: 'Запланированная ошибка первой демонстрационной попытки.',
  job_interrupted: 'Обработчик не восстановил задание в пределах лимита попыток.',
  job_error: 'Обработчик не смог завершить задание.',
}

export const dateTime = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'medium' })
