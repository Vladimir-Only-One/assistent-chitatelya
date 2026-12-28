import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { WorkPanel } from './WorkPanel'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает совпадающую цитату один раз и создаёт отдельную версию', async () => {
  const run = { id: 'old', version: 1, status: 'ready', phase: 'complete', total: 1, indexed: 1, analyzed: 1,
    requests: 1, settings: { genre: 'fiction', chunk_size: 800, provider: 'fixture', max_requests: 250 },
    result: { summary: 'Проверенное содержание', themes: [], connections: [], limitations: [],
      claims: [{ kind: 'event', text: 'Маяк светит.', quote: 'Маяк светит.', chunk_id: 'chunk' }] } }
  const fetchMock = vi.fn(async (_url: string, options?: RequestInit) => ({ ok: true, status: 200,
    json: async () => options?.method === 'POST' ? { ...run, id: 'new', version: 2, status: 'queued' } : [run] }))
  vi.stubGlobal('fetch', fetchMock)
  render(<WorkPanel bookId="book" openSource={vi.fn()} />)
  await screen.findByText('Проверенное содержание')
  expect(screen.getAllByText('Маяк светит.')).toHaveLength(1)
  fireEvent.click(screen.getByText('Создать новую версию анализа'))
  await waitFor(() => expect(fetchMock.mock.calls.some(([, options]) =>
    options?.method === 'POST' && JSON.parse(options.body as string).new_version === true)).toBe(true))
})

it('starts analysis, opens a verified quote and searches the source', async () => {
  const chunk = { id: 'chunk', section_id: 'section', position: 0, start_char: 10, end_char: 30,
    content: 'Море 🌊. Маяк светит.', heading: 'Глава', page_number: null, score: .9 }
  const run = { id: 'run', version: 1, status: 'ready', phase: 'complete', total: 1, indexed: 1, analyzed: 1,
    requests: 3, settings: { genre: 'fiction', chunk_size: 800, provider: 'fixture', max_requests: 250 },
    error_code: null, result: { summary: 'Русское содержание', themes: ['Маяк'], connections: [], limitations: [],
      claims: [{ kind: 'event', text: 'Маяк светит', chunk_id: 'chunk', quote: 'Маяк светит.' }] } }
  const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
    const data = url.endsWith('/search') ? [chunk] : url.includes('/chunks/') ? chunk :
      options?.method === 'POST' ? run : []
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  const openSource = vi.fn()
  render(<WorkPanel bookId="book" openSource={openSource} />)
  fireEvent.click(screen.getByText('Анализировать'))
  await screen.findByText('Русское содержание')
  fireEvent.click(screen.getByText('Открыть источник'))
  await waitFor(() => expect(openSource).toHaveBeenCalledWith('section', 18))
  fireEvent.change(screen.getByLabelText('Запрос по тексту'), { target: { value: 'маяк' } })
  fireEvent.click(screen.getByText('Найти в тексте'))
  await screen.findByText(/сходство 0.900/)
  expect(fetchMock).toHaveBeenCalledWith('/api/books/book/work/run/search', expect.objectContaining({ method: 'POST' }))
})
