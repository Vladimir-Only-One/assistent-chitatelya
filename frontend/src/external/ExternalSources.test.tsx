import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ExternalSources } from './ExternalSources'
import type { Material } from './types'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const response = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })
const material: Material = {
  id: 'm', search_id: 's', title: 'Вымышленный источник', author: null, url: 'https://example.org/a',
  excerpt: 'Фрагмент примера', limitations: 'Учебный пример', fixture: true, received_at: '2026-12-26T10:00:00Z',
  state: 'new', verification: 'unverified', note: '', book_id: null, question_id: null, version: 1,
}

function mockApi(executeError?: string) {
  let saved: Material[] = []
  let current = material
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/settings')) return response({ provider: 'fixture', enabled: true, request_limit: 20,
      budget: 0, used_requests: 0, used_cost: 0 })
    if (url.endsWith('/books')) return response([{ id: 'b', title: 'Книга' }])
    if (url.includes('/knowledge/nodes')) return response([{ id: 'q', name: 'Вопрос' }])
    if (url.includes('/external/materials?')) return response(saved)
    if (url.endsWith('/searches/preview')) return response({ id: 's', query: 'Выбор', provider: 'fixture',
      estimated_cost: 0, budget: 0, used_requests: 0, request_limit: 20, transmitted_fields: ['query'] }, 201)
    if (url.endsWith('/cancel')) return response({ status: 'cancelled' })
    if (url.endsWith('/execute')) return executeError ? response({ error: { message: executeError } }, 429)
      : response({ id: 's', query: 'Выбор', provider: 'fixture', status: 'succeeded', materials: [current] })
    if (url.includes('/materials/m') && init?.method === 'PATCH') {
      const body = JSON.parse(init.body as string)
      current = { ...current, ...body, verification: 'user_reviewed', version: current.version + 1 }
      saved = [current]
      return response(current)
    }
    if (url.includes('/materials/m') && init?.method === 'DELETE') { saved = []; return response(null, 204) }
    return response([])
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function prepare() {
  fireEvent.change(await screen.findByLabelText('Поисковый запрос'), { target: { value: 'Выбор' } })
  fireEvent.click(screen.getByText('Подготовить поиск'))
  await screen.findByRole('region', { name: 'Согласие на поиск' })
}

it('показывает передаваемые данные и отменяет поиск без отправки', async () => {
  const fetchMock = mockApi()
  render(<ExternalSources />)
  await prepare()
  expect(screen.getByText(/Передаётся только запрос/)).toBeTruthy()
  fireEvent.click(screen.getByText('Отменить или изменить запрос'))
  await screen.findByText(/Отправка отменена/)
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/execute'))).toBe(false)
})

it('позволяет проверить, связать и сохранить материал', async () => {
  const fetchMock = mockApi()
  render(<ExternalSources />)
  await prepare()
  fireEvent.click(screen.getByText('Согласиться и искать'))
  await screen.findByRole('heading', { name: material.title })
  fireEvent.click(screen.getByText('Открыть источник'))
  expect(screen.getByText('Фрагмент примера')).toBeTruthy()
  fireEvent.click(screen.getByText('Подготовить сохранение'))
  const card = screen.getByRole('heading', { name: material.title }).closest('article')!
  const form = within(card)
  fireEvent.change(form.getByLabelText('Пояснение'), { target: { value: 'Моё пояснение' } })
  fireEvent.change(form.getByLabelText('Книга'), { target: { value: 'b' } })
  fireEvent.click(form.getByLabelText(/Я просмотрел источник/))
  fireEvent.click(form.getByText('Сохранить'))
  await screen.findByText('Пояснение Моё пояснение')
  const patch = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH')
  expect(JSON.parse(patch![1]!.body as string)).toMatchObject({ book_id: 'b', reviewed: true, state: 'saved' })
  const updatedCard = screen.getAllByRole('heading', { name: material.title })[0].closest('article')!
  fireEvent.click(within(updatedCard).getByText('Удалить'))
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
  fireEvent.click(within(updatedCard).getByText('Подтвердить удаление'))
  await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(true))
})

it('показывает причину превышения лимита', async () => {
  mockApi('Достигнут дневной лимит запросов или бюджета.')
  render(<ExternalSources />)
  await prepare()
  fireEvent.click(screen.getByText('Согласиться и искать'))
  expect((await screen.findByRole('alert')).textContent).toContain('лимит')
})

it('использует актуальную версию при удалении сразу после редактирования', async () => {
  const saved = { ...material, state: 'saved' as const, verification: 'user_reviewed' as const, note: 'Старое' }
  let patched = false
  let deletedUrl = ''
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/settings')) return response({ provider: 'fixture', enabled: true, request_limit: 20,
      budget: 0, used_requests: 0, used_cost: 0 })
    if (url.includes('/external/materials?')) {
      if (patched) return new Promise(() => {}) // Задержка обновления списка после сохранения.
      return response([saved])
    }
    if (init?.method === 'PATCH') {
      patched = true
      return response({ ...saved, note: 'Новое', version: 2 })
    }
    if (init?.method === 'DELETE') { deletedUrl = url; return response(null, 204) }
    return response([])
  }))
  render(<ExternalSources />)
  await screen.findByText('Пояснение Старое')
  fireEvent.click(screen.getByText('Редактировать'))
  fireEvent.change(screen.getByLabelText('Пояснение'), { target: { value: 'Новое' } })
  fireEvent.click(screen.getByText('Сохранить'))
  await screen.findByText('Пояснение Новое')
  fireEvent.click(screen.getByText('Удалить'))
  fireEvent.click(screen.getByText('Подтвердить удаление'))
  await waitFor(() => expect(deletedUrl).toContain('version=2'))
})
