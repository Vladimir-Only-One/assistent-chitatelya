import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ReadingPrivacy } from './ReadingPrivacy'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает локальный состав, требует подтверждения и отзывает согласие', async () => {
  const sources = [
    { id: 'book', version: 1, kind: 'book', origin: 'book', eligible: true,
      content: { title: 'Тестовая книга', fragments: ['Первый фрагмент', 'Второй фрагмент'] } },
    { id: 'portrait', version: 2, kind: 'portrait', origin: 'hypothesis', eligible: true,
      content: { text: 'Тестовая гипотеза' } },
    { id: 'private', version: 1, kind: 'private', origin: 'private', eligible: false, content: null },
  ]
  let state = 'prepared'
  let selection: object = {}
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown = []
    if (url.endsWith('/demo')) data = sources
    else if (url.endsWith('/previews') && init?.method === 'POST') {
      selection = JSON.parse(init.body as string)
      data = { id: 'preview', state, digest: 'a'.repeat(64), selection, messages: [
        { role: 'system', content: 'Инструкция' }, { role: 'user', content: 'Точные данные' }],
        excluded: [{ id: 'private', reason: 'Недоступен для передачи' }], model: 'gpt-6-luna',
        policy_version: 'v1', price_version: 'p1', input_bytes: 500, input_token_bound: 4596,
        max_input_tokens: 16000, max_output_tokens: 512, reserve_usd: '0.001', blockers: [],
        external_block_reason: 'Отправка выключена' }
    } else if (url.endsWith('/confirm')) { state = 'confirmed'; data = {
      id: 'preview', state, digest: 'a'.repeat(64), selection, messages: [], excluded: [], model: 'gpt-6-luna',
      policy_version: 'v1', price_version: 'p1', input_bytes: 500, input_token_bound: 4596,
      max_input_tokens: 16000, max_output_tokens: 512, reserve_usd: '0.001', blockers: [],
      external_block_reason: 'Отправка выключена' } }
    else if (url.endsWith('/revoke')) { state = 'revoked'; return { ok: true, status: 204 } }
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<ReadingPrivacy />)
  fireEvent.click(screen.getByText('Открыть тестовый набор'))
  await screen.findByText('Подготовить предпросмотр')
  fireEvent.change(screen.getByLabelText('Режим'), { target: { value: 'moderate' } })
  fireEvent.click(screen.getByRole('checkbox', { name: /Тестовая гипотеза/ }))
  fireEvent.click(screen.getByText('Подготовить предпросмотр'))
  await screen.findByText('Отправка выключена')
  const post = fetchMock.mock.calls.find(([url, init]) => url.endsWith('/previews') && init?.method === 'POST')!
  expect(JSON.parse(post[1]!.body as string)).toMatchObject({ mode: 'moderate', context: [{ id: 'portrait', version: 2 }] })
  const confirm = screen.getByText('Подтвердить снимок') as HTMLButtonElement
  expect(confirm.disabled).toBe(true)
  fireEvent.click(screen.getByLabelText('Подтверждаю этот снимок локально'))
  fireEvent.click(confirm)
  await screen.findByText('Отозвать согласие')
  fireEvent.click(screen.getByText('Отозвать согласие'))
  await screen.findByText(/Снимок · отозван/)
  expect(fetchMock.mock.calls.every(([url]) => url.startsWith('/api/'))).toBe(true)
})

it('изменение параметров требует нового предпросмотра', async () => {
  const book = { id: 'book', version: 1, kind: 'book', eligible: true,
    content: { title: 'Книга', fragments: ['Фрагмент'] } }
  const preview = { id: 'p', state: 'prepared', digest: 'a'.repeat(64), messages: [], excluded: [],
    model: 'gpt-6-luna', policy_version: 'v1', price_version: 'p1', input_bytes: 200,
    input_token_bound: 4296, max_input_tokens: 16000, max_output_tokens: 512, reserve_usd: '0.01',
    blockers: [], external_block_reason: 'Отправка выключена' }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => ({
    ok: true, status: 200, json: async () => url.endsWith('/demo') ? [book] :
      init?.method === 'POST' && url.endsWith('/previews') ? preview : [],
  })))
  render(<ReadingPrivacy />)
  fireEvent.click(screen.getByText('Открыть тестовый набор'))
  await screen.findByText('Подготовить предпросмотр')
  fireEvent.click(screen.getByText('Подготовить предпросмотр'))
  await screen.findByText('Отправка выключена')
  fireEvent.click(screen.getByLabelText('Подтверждаю этот снимок локально'))
  fireEvent.change(screen.getByLabelText('Модель'), { target: { value: 'gpt-other' } })
  await waitFor(() => expect((screen.getByText('Подтвердить снимок') as HTMLButtonElement).disabled).toBe(true))
  expect(screen.getByText(/Параметры изменились/)).toBeTruthy()
})

it.each([false, true])('сохраняет раскрытый снимок при проверке, устарел=%s', async (outdated) => {
  const book = { id: 'book', version: 1, kind: 'book', eligible: true,
    content: { title: 'Книга', fragments: ['Фрагмент'] } }
  const preview = { id: 'p', state: 'prepared', digest: 'a'.repeat(64), messages: [
    { role: 'system', content: 'Сохранённая инструкция' }, { role: 'user', content: 'Сохранённые данные' }],
    excluded: [], model: 'gpt-6-luna', policy_version: 'v1', price_version: 'p1', input_bytes: 200,
    input_token_bound: 4296, max_input_tokens: 16000, max_output_tokens: 512, reserve_usd: '0.01',
    blockers: [], external_block_reason: 'Отправка выключена' }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/previews/p') && outdated) return {
      ok: false, status: 409, json: async () => ({ error: { code: 'privacy_stale',
        message: 'Выбранный источник изменён или удалён. Подготовьте новый просмотр.' } }),
    }
    return { ok: true, status: 200, json: async () => url.endsWith('/demo') ? [book] :
      (init?.method === 'POST' && url.endsWith('/previews')) || url.endsWith('/previews/p') ? preview : [] }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<ReadingPrivacy />)
  fireEvent.click(screen.getByText('Открыть тестовый набор'))
  await screen.findByText('Подготовить предпросмотр')
  fireEvent.click(screen.getByText('Подготовить предпросмотр'))
  await screen.findByText('Отправка выключена')
  const details = screen.getByText('Точные сообщения и выбранные данные').parentElement as HTMLDetailsElement
  details.open = true
  fireEvent.click(screen.getByLabelText('Подтверждаю этот снимок локально'))
  fireEvent.click(screen.getByText('Проверить актуальность снимка'))
  if (outdated) await screen.findByRole('alert')
  else await screen.findByText('Снимок актуален')
  expect(screen.getByText('Точные сообщения и выбранные данные').parentElement).toBe(details)
  expect(details.open).toBe(true)
  expect(screen.getByText('Сохранённые данные')).toBeTruthy()
  const confirm = screen.getByText('Подтвердить снимок') as HTMLButtonElement
  expect(confirm.disabled).toBe(outdated)
  if (outdated) {
    expect(screen.getByRole('alert').textContent).toContain('источник изменён или удалён')
    expect((screen.getByLabelText('Подтверждаю этот снимок локально') as HTMLInputElement).disabled).toBe(true)
  }
  expect(fetchMock.mock.calls.every(([url]) => url.startsWith('/api/'))).toBe(true)
})
