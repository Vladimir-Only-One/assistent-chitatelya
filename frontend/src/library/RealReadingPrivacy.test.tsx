import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { RealReadingPrivacy } from './RealReadingPrivacy'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('выбирает только явные фрагменты и подтверждает локальный снимок', async () => {
  const book = { id: 'book', title: 'Вымышленная книга', status: 'ready', version: 1,
    sections: [{ id: 'section', position: 0 }] }
  const item = { id: 'item', version: 2, content: 'Вымышленное высказывание' }
  const snapshot = { id: 'preview', state: 'prepared', digest: 'a'.repeat(64), model: 'gpt-6-luna',
    policy_version: 'v1', price_version: 'p1', reserve_usd: '0.01', input_token_bound: 5000,
    max_input_tokens: 16000, max_output_tokens: 512, blockers: [], expires_at: '2027-01-01T00:00:00Z',
    data: { book_id: 'book', book_version: 1, goal: 'Цель', fragments: [
      { section_id: 'section', offset: 0, length: 4, text: 'Тест' }], context: [] },
    messages: [{ role: 'user', content: 'Тест' }] }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown
    if (url === '/api/books') data = [book]
    else if (url === '/api/books/book') data = book
    else if (url.includes('/sections/section?')) data = { content: 'Тест' }
    else if (url.endsWith('/candidates')) data = { allowed: [item], excluded: [{ id: 'hidden', reason: 'Гипотезы исключены' }] }
    else if (url.endsWith('/confirm')) data = { ...snapshot, state: 'confirmed' }
    else if (url.endsWith('/revoke')) return { ok: true, status: 204 }
    else if (url.endsWith('/previews')) data = init?.method === 'POST' ? snapshot : []
    else throw new Error('Unexpected request')
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<RealReadingPrivacy />)
  fireEvent.click(screen.getByText('Открыть выбор материалов'))
  await screen.findByLabelText('Книга для просмотра')
  fireEvent.change(screen.getByLabelText('Книга для просмотра'), { target: { value: 'book' } })
  await screen.findByLabelText('Раздел')
  expect((screen.getByRole('checkbox', { name: /Вымышленное высказывание/ }) as HTMLInputElement).checked).toBe(false)
  fireEvent.change(screen.getByLabelText('Длина фрагмента'), { target: { value: 4 } })
  fireEvent.click(screen.getByText('Добавить фрагмент'))
  await screen.findByText(/0 \+ 4 · Тест/)
  fireEvent.click(screen.getByText('Подготовить локальный снимок'))
  await screen.findByText(/Локальный снимок · prepared/)
  const call = fetchMock.mock.calls.find(([url, init]) => url.endsWith('/previews') && init?.method === 'POST')!
  expect(JSON.parse(call[1]!.body as string)).toMatchObject({ items: [], fragments: [
    { section_id: 'section', offset: 0, length: 4 }] })
  fireEvent.click(screen.getByLabelText('Подтверждаю только локальный снимок'))
  fireEvent.click(screen.getByText('Подтвердить локально'))
  await screen.findByText(/Локальный снимок · confirmed/)
  fireEvent.click(screen.getByText('Отозвать согласие'))
  await screen.findByText(/Согласие отозвано/)
  await waitFor(() => expect(fetchMock.mock.calls.every(([url]) => url.startsWith('/api/'))).toBe(true))
})
