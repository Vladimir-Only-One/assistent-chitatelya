import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { BookConnections } from './BookConnections'
import type { Connection } from './types'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const books = [
  { id: 'a', title: 'Первая книга', author: 'Автор', model: null, knowledge: [] },
  { id: 'b', title: 'Вторая книга', author: 'Автор', model: null, knowledge: [] },
]
const fragment = { section_id: 'section', offset_char: 0, heading: null, page_number: 1, section_position: 0, text: 'Текст книги' }
const saved: Connection = {
  id: 'comparison', topic: 'Выбор', similarities: 'Общее', differences: 'Разное', interpretation: 'Моя гипотеза',
  limitations: '', status: 'draft', version: 1, sources_changed: false, books: [
    { id: 'pa', book_id: 'a', title: 'Первая книга', available: true },
    { id: 'pb', book_id: 'b', title: 'Вторая книга', available: true },
  ], fragments: [{ ...fragment, id: 'f', position_id: 'pa', book_id: 'a', book_title: 'Первая книга', available: true }],
  available_source_books: 1, missing_sources: ['pb'],
}
const response = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })

it('сохраняет черновик с выбранными фрагментами двух книг', async () => {
  let created: unknown
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'POST') { created = JSON.parse(init.body as string); return response(saved, 201) }
    if (url.includes('/fragments')) return response({ items: [fragment], next_offset: null })
    if (url.endsWith('/books')) return response(books)
    if (url.endsWith('/comparison')) return response(saved)
    return response([])
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<BookConnections openSource={vi.fn()} />)
  await screen.findByText('Сравнений нет.')
  fireEvent.click(screen.getByText('Создать сравнение'))
  fireEvent.change(screen.getByLabelText('Тема или вопрос'), { target: { value: 'Выбор' } })
  fireEvent.click(screen.getByLabelText(/Первая книга · Автор/))
  fireEvent.click(screen.getByLabelText(/Вторая книга · Автор/))
  for (const title of ['Фрагменты · Первая книга', 'Фрагменты · Вторая книга']) {
    const group = await screen.findByRole('group', { name: title })
    fireEvent.click(await within(group).findByLabelText(/Страница 1/))
  }
  fireEvent.change(screen.getByLabelText('Интерпретация пользователя'), { target: { value: 'Моя гипотеза' } })
  fireEvent.click(screen.getByText('Сохранить черновик'))
  await screen.findByRole('heading', { name: 'Выбор' })
  expect(created).toMatchObject({ book_ids: ['a', 'b'], fragments: [
    { book_id: 'a', section_id: 'section', offset_char: 0 }, { book_id: 'b', section_id: 'section', offset_char: 0 }] })
})

it('открывает источник и требует явной проверки и подтверждения удаления', async () => {
  let current = structuredClone(saved)
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/books')) return response(books)
    if (url.endsWith('/confirm')) { current = { ...current, status: 'confirmed', version: 2 }; return response(current) }
    if (url.endsWith('/deletion')) return response({ version: 2, book_count: 2, fragment_count: 1 })
    if (init?.method === 'DELETE') return response(null, 204)
    if (url.endsWith('/comparison')) return response(current)
    return response([{ id: current.id, topic: current.topic, status: current.status, book_titles: ['А', 'Б'] }])
  })
  vi.stubGlobal('fetch', fetchMock)
  const open = vi.fn()
  render(<BookConnections openSource={open} />)
  fireEvent.click(await screen.findByRole('button', { name: /Выбор/ }))
  await screen.findByRole('heading', { name: 'Выбор' })
  fireEvent.click(screen.getByText('Открыть источник'))
  expect(open).toHaveBeenCalledWith('a', 'section', 0)
  expect((screen.getByText('Подтвердить') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByLabelText('Я проверил источники'))
  fireEvent.click(screen.getByText('Подтвердить'))
  await screen.findByText('Подтверждено · версия 2')
  fireEvent.click(screen.getByText('Удалить'))
  await screen.findByText(/Книги сохранятся/)
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
  fireEvent.click(screen.getByText('Подтвердить удаление'))
  await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(true))
})

it('показывает ошибку сервера и сохраняет введённый текст', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/books')
    ? response(books) : response({ error: { message: 'Источник недоступен' } }, 422)))
  render(<BookConnections openSource={vi.fn()} />)
  await screen.findByRole('alert')
  fireEvent.click(screen.getByText('Создать сравнение'))
  fireEvent.change(screen.getByLabelText('Тема или вопрос'), { target: { value: 'Тема' } })
  fireEvent.click(screen.getByText('Сохранить черновик'))
  expect((screen.getByLabelText('Тема или вопрос') as HTMLInputElement).value).toBe('Тема')
})
