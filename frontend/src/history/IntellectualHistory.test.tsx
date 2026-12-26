import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { IntellectualHistory } from './IntellectualHistory'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status })

it('фильтрует историю и открывает только выбранную доступную запись', async () => {
  const event = { kind: 'question', id: 'q', at: '2020-01-02T10:00:00Z', version: 1,
    title: 'Книга', status: 'closed', book_id: 'book', essay_id: 'essay' }
  const fetch = vi.fn(async (url: string) => {
    if (url.includes('/intellectual-history/question/q')) return response({ kind: 'question', value: { content: 'Почему?' } })
    return response({ events: [event], total: 1, complete: false })
  })
  vi.stubGlobal('fetch', fetch)
  const openBook = vi.fn(), openReflection = vi.fn()
  render(<IntellectualHistory openPortrait={vi.fn()} openBook={openBook} openReflection={openReflection} />)
  await screen.findByText(/История портрета неполна/)
  fireEvent.change(screen.getByLabelText('Тип события'), { target: { value: 'question' } })
  await waitFor(() => expect(fetch.mock.calls.some(([url]) => url.includes('kind=question'))).toBe(true))
  fireEvent.click(await screen.findByRole('button', { name: /Вопрос · Книга/ }))
  await screen.findByText('Почему?')
  fireEvent.click(screen.getByText('Открыть исходное эссе'))
  expect(openBook).toHaveBeenCalledWith('book', 'essay')
  fireEvent.click(screen.getByText('Открыть сохранённую запись'))
  expect(openReflection).toHaveBeenCalledWith('q')
})

it('показывает ошибку и повторяет загрузку', async () => {
  let attempts = 0
  vi.stubGlobal('fetch', vi.fn(async () => ++attempts === 1
    ? response({ error: { message: 'Ошибка истории' } }, 503)
    : response({ events: [], total: 0, complete: true })))
  render(<IntellectualHistory openPortrait={vi.fn()} openBook={vi.fn()} openReflection={vi.fn()} />)
  await screen.findByRole('alert')
  fireEvent.click(screen.getByText('Обновить историю'))
  await screen.findByText('Событий по выбранным условиям нет.')
})

it('переходит к сохранённому размышлению свободной беседы', async () => {
  const event = { kind: 'conversation_reflection', id: 'r', at: '2020-01-02T10:00:00Z', version: 1,
    title: 'Мысль', session_id: 'session' }
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('/conversation_reflection/r')
    ? response({ kind: 'conversation_reflection', value: { content: 'Мысль', session_id: 'session' } })
    : response({ events: [event], total: 1, complete: true })))
  const openInterview = vi.fn()
  render(<IntellectualHistory openPortrait={vi.fn()} openBook={vi.fn()} openReflection={vi.fn()} openInterview={openInterview} />)
  fireEvent.click(await screen.findByRole('button', { name: /Размышление беседы · Мысль/ }))
  fireEvent.click(await screen.findByText('Открыть исходную беседу'))
  expect(openInterview).toHaveBeenCalledWith('session', 'r')
})
