import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { KnowledgeMap } from './KnowledgeMap'
import type { KnowledgeSource, Node } from './types'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const source: KnowledgeSource = {
  id: 'attachment', source_type: 'book_fragment', source_id: 'chunk', title: 'Вымышленная книга',
  text: 'Текст фрагмента', book_id: 'book', section_id: 'section', offset_char: 12,
  essay_id: null, session_id: null, record_id: null,
}
const original: Node = {
  id: 'node', kind: 'concept', name: 'Выбор', description: 'Описание', status: 'draft', version: 1,
  sources: [source], edges: [],
}
const response = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })

it('показывает источник, открывает его и требует подтверждения удаления', async () => {
  let current = structuredClone(original)
  let deleted = false
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes('/deletion')) return response({ version: 1, impact: 'token', edges: [], source_count: 1 })
    if (init?.method === 'DELETE') { deleted = true; return response(null, 204) }
    if (url.includes('/confirm')) {
      current = { ...current, status: 'confirmed', version: 2 }; return response(current)
    }
    if (url.includes('/nodes/node')) return response(current)
    if (url.includes('/nodes')) return response(deleted ? [] : [current])
    return response([])
  })
  vi.stubGlobal('fetch', fetchMock)
  const open = vi.fn()
  render(<KnowledgeMap openSource={open} />)
  fireEvent.click(await screen.findByRole('button', { name: /Выбор · Черновик/ }))
  await screen.findByText('Текст фрагмента')
  fireEvent.click(screen.getByText('Открыть источник'))
  expect(open).toHaveBeenCalledWith(source)
  fireEvent.click(screen.getByText('Подтвердить'))
  await screen.findByText('Подтверждено · версия 2')
  fireEvent.click(screen.getByText('Удалить'))
  await screen.findByText('Подтвердить удаление')
  expect(deleted).toBe(false)
  fireEvent.click(screen.getByText('Подтвердить удаление'))
  await waitFor(() => expect(deleted).toBe(true))
  const deletion = fetchMock.mock.calls.find(([, init]) => init?.method === 'DELETE')
  expect(deletion?.[0]).toContain('version=1&impact=token&confirmed=true')
})

it('создаёт вопрос и передаёт фильтры серверу', async () => {
  let created: Node | undefined
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      const body = JSON.parse(init.body as string)
      created = { ...original, ...body, id: 'new', sources: [], edges: [] }
      return response(created, 201)
    }
    if (url.includes('/nodes/new')) return response(created)
    return response(created ? [created] : [])
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<KnowledgeMap openSource={vi.fn()} />)
  await screen.findByText('По выбранным условиям записей нет.')
  fireEvent.change(screen.getByLabelText('Поиск'), { target: { value: 'выбор' } })
  fireEvent.change(screen.getByLabelText('Тип', { exact: true }), { target: { value: 'question' } })
  fireEvent.change(screen.getByLabelText('Статус'), { target: { value: 'draft' } })
  fireEvent.change(screen.getByLabelText('Источник', { exact: true }), { target: { value: 'book_fragment' } })
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) =>
    url.includes('query=') && url.includes('kind=question') && url.includes('status=draft') &&
    url.includes('source_type=book_fragment'))).toBe(true))
  fireEvent.click(screen.getByText('Создать элемент'))
  const form = screen.getByRole('heading', { name: 'Новый элемент' }).closest('form')!
  fireEvent.change(within(form).getByLabelText('Тип элемента'), { target: { value: 'question' } })
  fireEvent.change(within(form).getByLabelText('Название'), { target: { value: 'Почему выбор?' } })
  fireEvent.click(within(form).getByText('Сохранить черновик'))
  await screen.findByRole('heading', { name: 'Почему выбор?' })
  expect(created?.kind).toBe('question')
})

it('показывает ошибку сервера и сохраняет форму при конфликте', async () => {
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init?: RequestInit) =>
    init?.method === 'POST' ? response({ error: { message: 'Такой элемент уже существует.' } }, 409) : response([])))
  render(<KnowledgeMap openSource={vi.fn()} />)
  await screen.findByText('По выбранным условиям записей нет.')
  fireEvent.click(screen.getByText('Создать элемент'))
  fireEvent.change(screen.getByLabelText('Название'), { target: { value: 'Выбор' } })
  fireEvent.click(screen.getByText('Сохранить черновик'))
  expect((await screen.findByRole('alert')).textContent).toContain('Такой элемент уже существует.')
  expect((screen.getByLabelText('Название') as HTMLInputElement).value).toBe('Выбор')
})
