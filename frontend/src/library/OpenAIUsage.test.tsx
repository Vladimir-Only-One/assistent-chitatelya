import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { OpenAIUsage, UnlinkedUsage } from './OpenAIUsage'

const empty = { completed: 0, unknown: 0, pending: 0, history_count: 0, page: 0, page_size: 50,
  accounted_usd: '0.000000000000', provisional_usd: '0', estimated_usd: null, missing_estimates: 0, history: [] }
const filled = { ...empty, completed: 1, unknown: 1, history_count: 2, accounted_usd: '0.52',
  provisional_usd: '0.5', estimated_usd: '0.015', missing_estimates: 1, history: [
    { id: 'one', created_at: '2026-12-27T10:00:00Z', model: 'fixture', operation: 'full_reading',
      status: 'succeeded', input_tokens: 12, output_tokens: 4, cached_tokens: 0,
      accounted_usd: '0.02', estimated_usage_usd: '0.015' },
    { id: 'two', created_at: '2026-12-26T10:00:00Z', model: 'fixture', operation: 'full_reading',
      status: 'unknown', input_tokens: null, output_tokens: null, cached_tokens: null,
      accounted_usd: '0.5', estimated_usage_usd: null },
  ] }

function response(data: unknown) {
  return new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } })
}
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает нулевые расходы и отдельно расчёт без данных', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => response(empty)))
  render(<OpenAIUsage bookId="empty" />)
  await screen.findByText('Учтено: 0 USD')
  expect(screen.getByText('Расчёт по токенам: Нет данных')).toBeTruthy()
  expect(screen.getByText(/Выполнено запросов: 0/)).toBeTruthy()
})

it('показывает историю, неопределённость и обновляет данные при смене книги', async () => {
  const fetcher = vi.fn(async (path: string) => response(path.includes('/first/') ? filled : empty))
  vi.stubGlobal('fetch', fetcher)
  const view = render(<OpenAIUsage key="first" bookId="first" />)
  await screen.findByText('Учтено: 0.52 USD')
  expect(screen.getByText(/Неопределённых исходов: 1/)).toBeTruthy()
  expect(screen.getByText(/предварительное начисление/)).toBeTruthy()
  expect(screen.getByText(/fixture · full_reading · Исход неизвестен/)).toBeTruthy()
  view.rerender(<OpenAIUsage key="second" bookId="second" />)
  await screen.findByText('Учтено: 0 USD')
  expect(screen.queryByText('Учтено: 0.52 USD')).toBeNull()
  expect(fetcher.mock.calls.map(call => call[0])).toEqual(['/api/books/first/usage?page=0', '/api/books/second/usage?page=0'])
})

it('запрашивает непривязанные расходы только при раскрытии', async () => {
  const fetcher = vi.fn(async () => response(empty))
  vi.stubGlobal('fetch', fetcher)
  const { container } = render(<UnlinkedUsage />)
  expect(fetcher).not.toHaveBeenCalled()
  const details = container.querySelector('details')!
  details.open = true
  fireEvent(details, new Event('toggle'))
  await screen.findByText('Учтено: 0 USD')
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith('/api/books/unlinked-usage?page=0', expect.anything()))
})
