import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { FullReadingPanel } from './FullReadingPanel'
import { FullDiscussion } from './FullDiscussion'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('требует обновления снимка и согласия, внешний запуск отключён', async () => {
  const item = { id: 'item', version: 2, text: 'Выбор важен', reason: 'Совпадение' }
  const snapshot = { context: [item], parts: [{ section: 'section', start: 0, end: 100 }],
    steps: [{ kind: 'part' }, { kind: 'essay' }], reserve_usd: '0.01', model: 'gpt-6-luna',
    book_version: 1, categories: ['книга'], goal: 'Выбор', style: 'first_person', pages: '1-2' }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown = []
    if (url.endsWith('/full-readings/preview')) {
      const body = JSON.parse(init!.body as string)
      data = { id: 'plan', digest: 'digest', state: 'prepared', suggested: [item],
        snapshot: { ...snapshot, context: body.items === null ? [item] : [] } }
    } else if (url.endsWith('/launch')) data = { essay_id: 'essay' }
    else if (url.endsWith('/full-readings/plan')) data = { id: 'plan', digest: 'digest', state: 'ready',
      essay_id: 'essay', snapshot: { ...snapshot, context: [] } }
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  const open = vi.fn()
  render(<FullReadingPanel bookId="book" openEssay={open} />)
  fireEvent.change(screen.getByLabelText('Цель чтения'), { target: { value: 'Выбор' } })
  fireEvent.click(screen.getByText('Подготовить локальный план'))
  await screen.findByText(/Выбор важен/)
  fireEvent.click(screen.getByRole('checkbox', { name: /Выбор важен/ }))
  expect((screen.getByText('Запустить локальную проверку') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByText('Обновить план с выбором'))
  await screen.findByText('Подтверждаю состав и параметры этого плана')
  fireEvent.click(screen.getByText('Подтверждаю состав и параметры этого плана'))
  expect((screen.getByText('Запустить утверждённую передачу') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByText('Запустить локальную проверку'))
  await screen.findByText('Открыть эссе')
  fireEvent.click(screen.getByText('Открыть эссе'))
  expect(open).toHaveBeenCalledWith('essay')
  const calls = fetchMock.mock.calls.filter(([url]) => url.endsWith('/preview'))
  expect(JSON.parse(calls[1][1]!.body as string).items).toEqual([])
})

it('показывает отдельный состав обсуждения перед ответом', async () => {
  const fetchMock = vi.fn(async (url: string) => {
    let data: unknown = []
    if (url.endsWith('/preview')) data = { id: 'turn', thread_id: 'thread', digest: 'hash',
      snapshot: { question: 'Возражение', essay_text: 'Абзац', note: null, source: { text: 'Маяк' },
        history: [], reserve_usd: '0.01', model: 'gpt-6-luna' } }
    if (url.endsWith('/confirm')) data = { thread_id: 'thread', result: { text: 'Ответ', quote: 'Маяк' } }
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<FullDiscussion bookId="book" essayId="essay" paragraph={0} />)
  fireEvent.click(screen.getByText('Обсудить с отдельным согласием'))
  fireEvent.change(screen.getByLabelText('Возражение или вопрос'), { target: { value: 'Возражение' } })
  fireEvent.click(screen.getByText('Предпросмотр реплики'))
  await screen.findByText('Состав отдельной передачи')
  expect((screen.getByText('Ответ локального собеседника') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByText('Подтверждаю этот состав'))
  fireEvent.click(screen.getByText('Ответ локального собеседника'))
  await waitFor(() => expect(screen.getByText('Собеседник: Ответ')).toBeTruthy())
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/confirm'))).toBe(true)
})
