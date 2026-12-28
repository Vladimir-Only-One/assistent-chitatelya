import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from './App'
import type { History, Job, Readiness } from './api'

const readiness: Readiness = { ready: true, database: true, schema: true, worker: false, llm_configured: true }
const now = '2026-12-23T12:00:00Z'
const dialog = { id: 'dialog-test', title: 'Вымышленный диалог', created_at: now, updated_at: now }
const history: History = { messages: [], operations: [], max_chars: 1000, max_attempts: 3 }

function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
}

function mockServer(handler: (path: string, method: string, body: Record<string, unknown> | null) => Promise<Response> | Response) {
  const mocked = vi.fn(async (path: string, init?: RequestInit) => path === '/api/auth/session'
    ? json({ mode: 'local', authenticated: true, csrf: null }) : path === '/api/books' ? json([]) : handler(
    path, init?.method ?? 'GET', init?.body ? JSON.parse(String(init.body)) : null,
  ))
  vi.stubGlobal('fetch', mocked)
  return mocked
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('Локальный интерфейс', () => {
  it('показывает отдельно недоступность БД, обработчика и конфигурации модели', async () => {
    mockServer(path => path === '/api/ready'
      ? json({ ...readiness, ready: false, database: false, schema: false, llm_configured: false }, 503)
      : json({ error: { message: 'База недоступна' } }, 503))
    render(<App />)
    const system = await screen.findByRole('region', { name: 'Состояние системы' })
    await waitFor(() => expect(system.textContent).toContain('База данных недоступна'))
    expect(system.textContent).toContain('Обработчик недоступен')
    expect(system.textContent).toContain('OpenAI не настроен')
    expect(screen.queryByText('Сервер недоступен')).toBeNull()
  })

  it('выводит состояние недоступного backend', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))
    render(<App />)
    expect(await screen.findByText('Сервер недоступен')).toBeTruthy()
  })

  it('блокирует повторное нажатие, отображает сохранённые реплики и usage', async () => {
    let finish!: (response: Response) => void
    const sent = new Promise<Response>(resolve => { finish = resolve })
    const fetch = mockServer((path, method) => {
      if (path === '/api/ready') return json(readiness)
      if (path === '/api/dialogs') return json([dialog])
      if (method === 'POST') return sent
      return json(history)
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Тестовый диалог' }))
    const field = await screen.findByLabelText('Тестовое сообщение')
    fireEvent.change(field, { target: { value: 'Синтетический вопрос' } })
    fireEvent.click(screen.getByRole('button', { name: 'Отправить в OpenAI' }))
    const waiting = await screen.findByRole('button', { name: 'Ожидаем ответ…' }) as HTMLButtonElement
    expect(waiting.disabled).toBe(true)
    fireEvent.click(waiting)
    expect(fetch.mock.calls.filter(call => call[1]?.method === 'POST')).toHaveLength(1)
    finish(json({
      ...history,
      messages: [
        { id: 'user', role: 'user', content: 'Синтетический вопрос', turn: 1, created_at: now, operation_id: null },
        { id: 'assistant', role: 'assistant', content: 'Синтетический ответ', turn: 1, created_at: now, operation_id: 'op' },
      ],
      operations: [{ id: 'op', message_id: 'user', retry_of: null, correlation_id: 'correlation-test', model: 'model-fixture', status: 'succeeded',
        error_code: null, input_tokens: 14, output_tokens: null, total_tokens: null, duration_ms: 10, created_at: now }],
    }))
    expect(await screen.findByText('Синтетический ответ')).toBeTruthy()
    fireEvent.click(screen.getByText('Ответ получен · model-fixture'))
    expect(screen.getByText('14')).toBeTruthy()
    expect(screen.getAllByText('нет данных')).toHaveLength(2)
  })

  it('показывает сохранённый результат и предлагает повтор только после ошибки', async () => {
    const failed: Job = { id: 'job-test', type: 'demo', status: 'failed', attempts: 1, max_attempts: 3, progress: 1, error_code: 'demo_failure', created_at: now, updated_at: now, result: null }
    const done: Job = { ...failed, status: 'succeeded', progress: 3, error_code: null, result: { lines: 2, words: 8 } }
    let rows = [failed]
    const fetch = mockServer((path, method) => {
      if (path === '/api/ready') return json(readiness)
      if (path === '/api/dialogs') return json([])
      if (method === 'POST' && path.endsWith('/retry')) {
        rows = [done]
        return json(done)
      }
      return json(rows)
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Фоновые задания' }))
    const retry = await screen.findByRole('button', { name: 'Повторить задание' })
    expect(screen.getByText(/Запланированная ошибка/)).toBeTruthy()
    fireEvent.click(retry)
    expect(await screen.findByText('3 из 3 шагов')).toBeTruthy()
    expect(screen.getByText('8')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Повторить задание' })).toBeNull()
    await waitFor(() => expect(fetch.mock.calls.some(call => call[0] === '/api/jobs/job-test/retry')).toBe(true))
  })
})
