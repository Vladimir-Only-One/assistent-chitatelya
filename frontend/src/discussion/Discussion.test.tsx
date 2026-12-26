import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { Reflections, SelectionActions } from './Discussion'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('сохраняет вопрос с выбранным источником и позволяет отменить ввод', async () => {
  const fetchMock = vi.fn(async () => ({ ok: true, status: 201, json: async () => ({ id: 'saved' }) }))
  vi.stubGlobal('fetch', fetchMock)
  render(<SelectionActions selection={{ essay_id: 'essay', paragraph: 2, note_index: 4 }} />)
  fireEvent.click(screen.getByText('Отложить вопрос'))
  fireEvent.click(screen.getByText('Отмена'))
  fireEvent.click(screen.getByText('Отложить вопрос'))
  fireEvent.change(screen.getByLabelText('Вопрос'), { target: { value: 'Почему герой молчит?' } })
  fireEvent.click(screen.getByText('Сохранить'))
  await screen.findByText('Запись сохранена.')
  const [url, options] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
  expect(url).toBe('/api/discussion/reflections')
  expect(JSON.parse(options.body as string)).toMatchObject({
    essay_id: 'essay', paragraph: 2, note_index: 4, kind: 'question', content: 'Почему герой молчит?' })
})

it('открывает источник и требует подтверждения удаления записи', async () => {
  const row = { id: 'r', essay_id: 'e', book_id: 'b', book_title: 'Маяк', kind: 'question',
    content: 'Почему?', status: 'open', version: 1, updated_at: '2026-12-26T00:00:00Z' }
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => ({
    ok: true, status: 200, json: async () => init?.method === 'DELETE' ? null : [row],
  }))
  vi.stubGlobal('fetch', fetchMock)
  const open = vi.fn()
  render(<Reflections openSource={open} />)
  await screen.findByText('Почему?')
  fireEvent.click(screen.getByText('Открыть источник'))
  expect(open).toHaveBeenCalledWith('b', 'e')
  fireEvent.click(screen.getByText('Удалить'))
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(false)
  fireEvent.click(screen.getByText('Подтвердить удаление'))
  await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE')).toBe(true))
})
