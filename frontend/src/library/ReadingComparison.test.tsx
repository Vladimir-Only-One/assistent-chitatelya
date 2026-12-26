import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ReadingComparison } from './ReadingComparison'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const side = { id: 'a', created_at: '2020-01-01T00:00:00Z', historical_at: null, history_complete: null,
  settings: { goal: 'Выбор', mode: 'neutral', pages: '1-2', run_version: 1, generator: 'fixture' },
  paragraphs: [{ text: 'Текст прочтения', sources: [{ id: 'c', section_id: 's', start: 5, end: 15 }], unavailable: false }],
  notes: [], short_source: true }

it('сравнивает разные готовые эссе и открывает проверенный источник', async () => {
  const fetch = vi.fn(async (_url: string) => new Response(JSON.stringify({ compatible: true, different_runs: true,
    left: side, right: { ...side, id: 'b' }, overlaps: [{ left: 0, right: 0 }],
    context_comparison: [], source_comparison: [{ side: 0, source: side.paragraphs[0].sources[0], shared: true }],
    note_kinds: { common: [], left_only: [], right_only: [] } }), { status: 200 }))
  vi.stubGlobal('fetch', fetch)
  const openSource = vi.fn()
  render(<ReadingComparison bookId="book" openSource={openSource} essays={[
    { id: 'a', status: 'ready', created_at: side.created_at }, { id: 'b', status: 'ready', created_at: side.created_at }]} />)
  fireEvent.click(screen.getByText('Сравнить прочтения'))
  fireEvent.click(screen.getByText('Показать сравнение'))
  await screen.findByText(/Версии анализа различаются/)
  expect(fetch.mock.calls[0][0]).toContain('left=a')
  fireEvent.click(screen.getAllByRole('button', { name: /Оригинал 5/ })[0])
  expect(openSource).toHaveBeenCalledWith('s', 5)
  fireEvent.change(screen.getByLabelText('Второе прочтение'), { target: { value: 'a' } })
  await waitFor(() => expect((screen.getByText('Показать сравнение') as HTMLButtonElement).disabled).toBe(true))
})
