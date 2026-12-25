import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ReadingPanel } from './ReadingPanel'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает контекст, позволяет исключить его и открывает источники эссе', async () => {
  const context = [{ id: 'item', version: 2, kind: 'belief', origin: 'hypothesis',
    confirmation: 'unconfirmed', content: 'Важен выбор' }]
  const essay = { id: 'essay', run_id: 'run', status: 'ready', phase: 'complete',
    created_at: '2026-12-26T00:00:00Z', settings: { goal: 'Выбор', mode: 'deep', pages: '1-2', run_version: 1, generator: 'fixture' },
    context: [], result: { words: 300, range: [275, 550], short_source: false,
      paragraphs: [{ text: 'Связное эссе', sources: ['chunk'] }], limitations: [],
      notes: [{ paragraph: 0, kind: 'question', text: 'Вопрос для размышления', chunk_id: 'chunk',
        quote: 'Маяк', translation: null, provenance: 'reflection', context_id: null, context_version: null }] } }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown = []
    if (url.endsWith('/work')) data = [{ id: 'run', version: 1, status: 'ready' }]
    else if (url.endsWith('/preview')) data = { suggested_mode: 'moderate', reason: 'Есть контекст', items: context }
    else if (url.includes('/chunks/')) data = { section_id: 'section', start_char: 10, content: 'Маяк светит' }
    else if (url.endsWith('/readings') && init?.method === 'POST') data = essay
    else if (url.endsWith('/readings/essay')) data = essay
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  const openSource = vi.fn()
  render(<ReadingPanel bookId="book" openSource={openSource} />)
  await waitFor(() => expect((screen.getByLabelText('Версия анализа') as HTMLSelectElement).value).toBe('run'))
  fireEvent.change(screen.getByLabelText('Цель чтения'), { target: { value: 'Выбор' } })
  fireEvent.click(screen.getByText('Подобрать контекст'))
  await screen.findByText(/Есть контекст/)
  fireEvent.click(screen.getByRole('checkbox', { name: /Важен выбор/ }))
  fireEvent.change(screen.getByLabelText('Персонализация'), { target: { value: 'deep' } })
  fireEvent.click(screen.getByText('Создать эссе'))
  await screen.findByText('Связное эссе')
  const post = fetchMock.mock.calls.find(([url, init]) => url.endsWith('/readings') && init?.method === 'POST')!
  expect(JSON.parse(post[1]!.body as string)).toMatchObject({ mode: 'deep', context: [] })
  fireEvent.click(screen.getByRole('checkbox', { name: 'Вопрос' }))
  expect(screen.queryByText('Вопрос для размышления')).toBeNull()
  fireEvent.click(screen.getByRole('checkbox', { name: 'Вопрос' }))
  fireEvent.click(screen.getByText('Открыть источник'))
  await waitFor(() => expect(openSource).toHaveBeenCalledWith('section', 10))
  expect(screen.getByText('Экспорт Markdown').getAttribute('href')).toBe('/api/books/book/readings/essay/markdown')
})
