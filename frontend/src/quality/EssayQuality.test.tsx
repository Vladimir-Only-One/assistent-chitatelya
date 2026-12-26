import { cleanup, fireEvent, render, screen, within, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { EssayQuality } from './EssayQuality'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const response = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status })
const chunk = { id: '00000000-0000-4000-8000-000000120201', content: 'Тестовый фрагмент.', section_id: 'section-1', version: 1 }
const material = { settings: { goal: 'Цель чтения' }, chunks: [chunk], context: [] }
const usage = { model: 'gpt-6-luna', input_tokens: 10, output_tokens: 5, accounted_usd: '0.001',
  request_sha256: 'hash', status: 'succeeded', automatic: { passed: true, words: 300, missing_sources: [] } }
const answer = { paragraphs: [{ text: 'Текст эссе.', sources: [chunk.id] }],
  notes: [{ paragraph: 0, kind: 'personal', text: 'Акцент.', chunk_id: null, context_id: null }], limitations: ['Неизвестно.'] }
const item = { id: 'pair', version: 1, manifest_sha256: 'plan', evaluation: null,
  metadata: { material: { neutral: material, moderate: { ...material, context: [{ content: 'Риск' }] } },
    modes: { neutral: usage, moderate: { ...usage, automatic: { passed: false, words: 300,
      missing_sources: [{ note: 0, paragraph: 0, kind: 'personal' }] } } }, correction_test: 'Подставной транспорт.' },
  answers: { neutral: answer, moderate: answer } }

it('показывает исходный дефект и сохраняет решение независимо от проверки', async () => {
  let saved: unknown
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === 'PUT') {
      saved = JSON.parse(String(options.body))
      return response({ ...item, version: 2, evaluation: saved })
    }
    return response(url.endsWith('/pair') ? item : [{ id: 'pair' }])
  })
  vi.stubGlobal('fetch', fetch)
  render(<EssayQuality />)
  await screen.findByText(/Исходный дефект сохраняется/)
  expect(screen.getAllByRole('link', { name: 'Фрагмент 1' }).length).toBe(2)
  const groups = screen.getAllByRole('group')
  fireEvent.change(within(groups[0]).getByLabelText('Полезность'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Решение по паре'), { target: { value: 'accept_research' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить оценку' }))
  await screen.findByText('Оценка сохранена.')
  expect(saved).toMatchObject({ version: 1, decision: 'accept_research',
    neutral: { usefulness: 2, facts: 'pending' }, moderate: { usefulness: null } })
  expect(screen.getByText(/Исходный дефект сохраняется/)).toBeTruthy()
  expect(fetch.mock.calls.every(([url]) => url.startsWith('/api/essay-quality'))).toBe(true)
})

it('импортирует только после явного действия и показывает ошибку', async () => {
  const fetch = vi.fn(async (_url: string, options?: RequestInit) => options?.method === 'POST'
    ? response({ error: { message: 'Не найдены файлы пилота.' } }, 422) : response([]))
  vi.stubGlobal('fetch', fetch)
  render(<EssayQuality />)
  fireEvent.change(screen.getByLabelText('Абсолютный путь к папке исходного пилота'), { target: { value: 'C:\\pilot' } })
  fireEvent.click(screen.getByRole('button', { name: 'Импортировать пару' }))
  await screen.findByRole('alert')
  await waitFor(() => expect(fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(true))
})
