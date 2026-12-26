import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ReadingPrivacy } from './ReadingPrivacy'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('подтверждает снимок, запускает только локальное чтение и открывает сохранённый результат', async () => {
  const book = { id: 'book', version: 1, kind: 'book', origin: 'book', eligible: true,
    content: { title: 'Вымышленная книга', fragments: ['Хранитель зажёг фонарь.'] } }
  const portrait = { id: 'portrait', version: 1, kind: 'portrait', origin: 'direct_statement', eligible: true,
    content: { text: 'Мне интересен выбор.' } }
  let state = 'prepared'
  let selection: object = {}
  let launched = false
  const run = { id: 'essay', book_id: 'actual-book', preview_id: 'preview', digest: 'a'.repeat(64),
    status: 'ready', error_code: null, fragment_map: [{ index: 0, chunk_id: 'chunk', section_id: 'section', offset: 0 }],
    context: [{ id: 'portrait', version: 1, content: 'Мне интересен выбор.' }],
    result: { words: 12, paragraphs: [{ text: 'Локальный результат', sources: ['chunk'] }], notes: [] } }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown = []
    if (url.endsWith('/demo')) data = [book, portrait]
    else if (url.endsWith('/previews') && init?.method === 'POST') {
      selection = JSON.parse(init.body as string)
      data = { id: 'preview', state, digest: 'a'.repeat(64), selection, messages: [], excluded: [],
        model: 'gpt-6-luna', policy_version: 'v1', price_version: 'p1', input_bytes: 100,
        input_token_bound: 4196, max_input_tokens: 16000, max_output_tokens: 512, reserve_usd: '0.01',
        blockers: [], external_block_reason: 'Отправка выключена' }
    } else if (url.endsWith('/confirm')) {
      state = 'confirmed'
      data = { id: 'preview', state, digest: 'a'.repeat(64), selection, messages: [], excluded: [],
        model: 'gpt-6-luna', policy_version: 'v1', price_version: 'p1', input_bytes: 100,
        input_token_bound: 4196, max_input_tokens: 16000, max_output_tokens: 512, reserve_usd: '0.01',
        blockers: [], external_block_reason: 'Отправка выключена' }
    } else if (url.endsWith('/prepare-book')) data = { book_id: 'actual-book', run_id: 'work', status: 'ready' }
    else if (url.endsWith('/launch')) { launched = true; data = run }
    else if (url.endsWith('/revoke')) { state = 'revoked'; return { ok: true, status: 204 } }
    else if (url.endsWith('/runs/essay')) data = run
    else if (url.endsWith('/previews') && launched) data = [{ id: 'preview', state, essay_id: 'essay' }]
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<ReadingPrivacy />)
  fireEvent.click(screen.getByText('Открыть тестовый набор'))
  await screen.findByText('Подготовить предпросмотр')
  fireEvent.change(screen.getByLabelText('Режим'), { target: { value: 'moderate' } })
  fireEvent.click(screen.getByRole('checkbox', { name: /Мне интересен выбор/ }))
  fireEvent.click(screen.getByText('Подготовить предпросмотр'))
  await screen.findByLabelText('Подтверждаю этот снимок локально')
  fireEvent.click(screen.getByLabelText('Подтверждаю этот снимок локально'))
  fireEvent.click(screen.getByText('Подтвердить снимок'))
  const start = await screen.findByText('Запустить локальное чтение') as HTMLButtonElement
  expect(start.disabled).toBe(true)
  fireEvent.click(screen.getByText('Подготовить тестовую книгу'))
  await waitFor(() => expect(start.disabled).toBe(false))
  fireEvent.click(start)
  await screen.findByText(/Локальный результат/)
  const call = fetchMock.mock.calls.find(([url]) => url.endsWith('/launch'))!
  expect(JSON.parse(call[1]!.body as string)).toMatchObject({ digest: 'a'.repeat(64), request_key: expect.any(String) })
  fireEvent.click(screen.getAllByText('Отозвать согласие')[0])
  await screen.findByText(/Снимок · отозван/)
  expect(screen.getByText(/Локальный результат/)).toBeTruthy()
  fireEvent.click(screen.getAllByText('Открыть результат чтения')[0])
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/runs/essay'))).toBe(true))
  expect(fetchMock.mock.calls.every(([url]) => url.startsWith('/api/'))).toBe(true)
})
