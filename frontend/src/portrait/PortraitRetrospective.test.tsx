import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { Portrait } from './Portrait'
import type { Snapshot } from './types'

const at = '2020-01-02T10:00:00.123456Z'
const value: Snapshot = { kind: 'belief', content: 'Прежняя позиция', origin: 'hypothesis', actuality: 'past',
  confirmation: 'rejected', reviewed_at: null, arguments: null, conditions: 'Условие', valid_from: '2019-01-01',
  valid_until: null, topic_id: null, sources: [{ id: 'source', kind: 'manual', text: 'Основание', occurred_on: '2019-01-01',
    message_id: null, dialog_id: null, excerpt: null }], links: [], redacted_links: false }
function response(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает срез, основания и версии без изменения текущего портрета', async () => {
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    expect(init?.method ?? 'GET').toBe('GET')
    if (path === '/api/interests' || path === '/api/portrait?view=all') return response([])
    if (path.includes('/retrospective/events?')) return response({ events: [{ at, action: 'reviewed', items: [{ id: 'a', version: 2 }] }], total: 1, complete: true })
    if (path.includes('/retrospective/state?')) return response({ at, complete: true, items: [{ id: 'a', version: 2, changed_at: at, value }] })
    if (path.endsWith('/retrospective/items/a')) return response([{ version: 2, action: 'reviewed', reason: 'Причина решения', previous: { ...value, content: 'До решения' }, current: value, changed_at: at }])
    throw Error(path)
  })
  vi.stubGlobal('fetch', fetch)
  render(<Portrait />)
  fireEvent.click(await screen.findByRole('button', { name: 'История портрета' }))
  fireEvent.click(await screen.findByRole('button', { name: /Гипотеза рассмотрена/ }))
  expect(await screen.findByText('Историческая версия', { exact: false })).toBeTruthy()
  expect(screen.getByText('Отклонена пользователем')).toBeTruthy()
  fireEvent.click(screen.getByText('Основание · 2019-01-01'))
  expect(screen.getByText('Основание')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Версии элемента' }))
  expect(await screen.findByText('До решения')).toBeTruthy()
  expect(screen.getByText(/Причина решения/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Вернуться к текущему портрету' }))
  await screen.findByRole('button', { name: 'Новый элемент' })
  expect(fetch.mock.calls.some(([path]) => path.includes('retrospective/state') && path.includes('123456'))).toBe(true)
})

it('показывает ошибку и повторяет загрузку, поддерживает пустую историю', async () => {
  let attempts = 0
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path.includes('/retrospective/events?')) {
      if (!attempts++) return response({ error: { message: 'Ошибка загрузки' } }, 503)
      return response({ events: [], total: 0, complete: false })
    }
    return response([])
  }))
  render(<Portrait />)
  fireEvent.click(await screen.findByRole('button', { name: 'История портрета' }))
  expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Ошибка загрузки Повторить загрузку')
  fireEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
  expect(await screen.findByText('Событий по выбранным условиям нет.')).toBeTruthy()
  expect(screen.getByText(/Часть истории недоступна/)).toBeTruthy()
  await waitFor(() => expect(attempts).toBe(2))
})
