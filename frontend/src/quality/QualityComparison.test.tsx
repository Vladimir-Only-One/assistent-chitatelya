import { cleanup, fireEvent, render, screen, within, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { QualityComparison } from './QualityComparison'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status })
const usage = { usage_id: 'usage', request_sha256: 'abc', model: 'gpt-6-luna', policy_version: 'v1',
  price_version: 'p1', created_at: '2026-12-26T12:00:00Z', input_tokens: 10, output_tokens: 5,
  cached_tokens: 0, reserved_usd: '0.01', accounted_usd: '0.001' }
const item = { id: 'pair', version: 1, manifest_sha256: 'manifest', neutral_answer: '**Факт** F1',
  moderate_answer: 'Возможный риск F3', neutral_answer_sha256: 'a', moderate_answer_sha256: 'b',
  evaluation: null, metadata: { goal: 'Проверить события', provenance: 'local_pilot_files',
    response_authenticated: false, fragments: [{ id: 'F1', text: 'Лев зажёг фонарь.' },
      { id: 'F3', text: 'Лев оставил записку.' }], selected_context: 'Интерес к рискам',
    modes: { neutral: usage, moderate: usage } } }

it('показывает основания и сохраняет только заполненную ручную оценку', async () => {
  let body: Record<string, unknown> | undefined
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'PUT') {
      body = JSON.parse(String(options.body))
      return response({ ...item, version: 2, evaluation: body })
    }
    return response(url.endsWith('/pair') ? item : [{ id: 'pair' }])
  })
  vi.stubGlobal('fetch', fetch)
  render(<QualityComparison />)
  await screen.findByText('Проверить события')
  expect(screen.getByText('Контекст · не передавался')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'F1' }).getAttribute('href')).toBe('#quality-F1')
  const groups = screen.getAllByRole('group')
  expect(within(groups[0]).getByLabelText('Полезность')).toHaveProperty('value', '')
  for (const group of groups) {
    fireEvent.change(within(group).getByLabelText('Полезность'), { target: { value: '2' } })
    fireEvent.change(within(group).getByLabelText('Связность'), { target: { value: '0' } })
    for (const label of ['Факты', 'Ссылки на фрагменты', 'Точность цитат', 'Отделение интерпретаций', 'Контекст и цель']) {
      fireEvent.change(within(group).getByLabelText(label), { target: { value: 'true' } })
    }
    fireEvent.change(within(group).getByLabelText('Пояснение со ссылками'), { target: { value: 'Проверено по F1' } })
  }
  fireEvent.change(screen.getByLabelText('Итог по паре'), { target: { value: 'accept' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить оценку' }))
  await screen.findByText('Оценка сохранена.')
  expect(body).toMatchObject({ version: 1, decision: 'accept', neutral: { usefulness: 2, coherence: 0 },
    moderate: { usefulness: 2, coherence: 0 } })
  expect(fetch.mock.calls.every(([url]) => url.startsWith('/api/quality-comparisons'))).toBe(true)
})

it('показывает отсутствие импорта и ошибку без внешних запросов', async () => {
  let attempt = 0
  vi.stubGlobal('fetch', vi.fn(async () => ++attempt === 1
    ? response({ error: { message: 'Ошибка загрузки' } }, 503) : response([])))
  render(<QualityComparison />)
  await screen.findByRole('alert')
  fireEvent.click(screen.getByRole('button', { name: 'Обновить' }))
  await waitFor(() => expect(screen.getByText(/Сравнение ещё не импортировано/)).toBeTruthy())
})
