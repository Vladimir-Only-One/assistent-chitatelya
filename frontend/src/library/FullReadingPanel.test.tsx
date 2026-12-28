import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { FullReadingPanel } from './FullReadingPanel'
import { FullDiscussion } from './FullDiscussion'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('передаёт включительный диапазон глав в локальный план', async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown = []
    if (url.endsWith('/chapters')) data = [
      { id: 'a', position: 0, heading: 'Начало' }, { id: 'b', position: 1, heading: 'Граница' },
      { id: 'c', position: 2, heading: 'Исключено' }]
    if (url.endsWith('/preview')) {
      const body = JSON.parse(init!.body as string)
      data = { id: 'plan', digest: 'hash', state: 'prepared', snapshot: {
        context: [], parts: [], steps: [], categories: [], model: 'gpt-6-luna', book_version: 1,
        reserve_usd: '0.1', goal: body.goal, style: 'first_person', pages: '3-4',
        chapter_range: { start_heading: 'Начало', end_heading: 'Граница' } } }
    }
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<FullReadingPanel bookId="book" openEssay={vi.fn()} />)
  fireEvent.click(await screen.findByLabelText('Выбрать диапазон глав'))
  fireEvent.change(screen.getByLabelText('Последняя глава включительно'), { target: { value: 'b' } })
  fireEvent.change(screen.getByLabelText('Цель чтения'), { target: { value: 'Осмысление' } })
  fireEvent.click(screen.getByText('Подготовить локальный план'))
  await screen.findByText(/Главы включительно/)
  const call = fetchMock.mock.calls.find(([url]) => url.endsWith('/preview'))!
  expect(JSON.parse(call[1]!.body as string).chapter_range).toEqual({ start_id: 'a', end_id: 'b' })
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/launch'))).toBe(false)
})

it('восстанавливает диапазон и параметры при открытии сохранённого плана', async () => {
  const item = { id: 'portrait', version: 2, text: 'Подтверждённое мнение', reason: 'Совпадение' }
  const snapshot = { context: [item], parts: [], steps: [], categories: [], model: 'gpt-6-luna',
    book_version: 1, reserve_usd: '0.1', goal: 'Цель из плана', style: 'first_person', pages: '3-4',
    genre: 'philosophy', chapter_range: { start_id: 'a', end_id: 'b', start_heading: 'Начало', end_heading: 'Граница' } }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown = []
    if (url.endsWith('/chapters')) data = [
      { id: 'a', position: 0, heading: 'Начало' }, { id: 'b', position: 1, heading: 'Граница' },
      { id: 'c', position: 2, heading: 'Исключено' }]
    else if (url.endsWith('/full-readings')) data = [{ id: 'saved', state: 'prepared', created_at: '2026-12-27T00:00:00Z' }]
    else if (url.endsWith('/full-readings/saved')) data = { id: 'saved', digest: 'hash', state: 'prepared', snapshot }
    else if (url.endsWith('/preview')) data = { id: 'new', digest: 'newhash', state: 'prepared', snapshot, suggested: [item] }
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<FullReadingPanel bookId="book" openEssay={vi.fn()} />)
  fireEvent.click(await screen.findByText('План'))
  await screen.findByText(/Главы включительно/)
  expect((screen.getByLabelText('Последняя глава включительно') as HTMLSelectElement).value).toBe('b')
  fireEvent.click(screen.getByRole('checkbox', { name: /Подтверждённое мнение/ }))
  fireEvent.click(screen.getByText('Обновить план с выбором'))
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/preview'))).toBe(true))
  const body = JSON.parse(fetchMock.mock.calls.find(([url]) => url.endsWith('/preview'))![1]!.body as string)
  expect(body).toMatchObject({ goal: 'Цель из плана', pages: '3-4', genre: 'philosophy',
    chapter_range: { start_id: 'a', end_id: 'b' }, items: [] })
})

it('готовит отдельный финальный план без запуска передачи', async () => {
  const snapshot = { context: [], parts: [], steps: [{ kind: 'essay' }], categories: [],
    model: 'gpt-6-luna', book_version: 1, reserve_usd: '0.006048', goal: 'Цель', style: 'literary', pages: '1-2' }
  const failed = { id: 'old', digest: 'old-hash', state: 'failed', snapshot,
    progress: [{ position: 0, state: 'pending', validation_error: 'source_id' }] }
  const fetchMock = vi.fn(async (url: string) => {
    const data = url.endsWith('/prepare-final') ? { id: 'new', digest: 'new-hash', state: 'prepared',
      snapshot: { ...snapshot, planned_requests: 1, reused_steps: 17, reuse: { plan_id: 'old' } } } :
      url.endsWith('/full-readings/old') ? failed : url.endsWith('/full-readings') ?
        [{ id: 'old', state: 'failed', created_at: '2026-12-27T00:00:00Z' }] : []
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<FullReadingPanel bookId="book" openEssay={vi.fn()} />)
  await screen.findByText('История полных прочтений')
  fireEvent.click(screen.getByText('План'))
  fireEvent.click(await screen.findByText('Подготовить только финальное эссе'))
  await screen.findByText(/сохранённые шаги: 17/)
  expect((screen.getByText('Запустить утверждённую передачу') as HTMLButtonElement).disabled).toBe(true)
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/launch'))).toBe(false)
})

it('готовит двойной объём без отправки', async () => {
  const snapshot = { context: [], parts: [], steps: [{ kind: 'essay' }], categories: [],
    model: 'gpt-6-luna', book_version: 1, reserve_usd: '0.029', goal: 'Цель', style: 'first_person', pages: '3-4' }
  const failed = { id: 'old', digest: 'old-hash', state: 'failed', snapshot,
    progress: [{ position: 0, state: 'pending', validation_error: 'length' }] }
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
    const data = url.endsWith('/prepare-final') ? { id: 'new', digest: 'new-hash', state: 'prepared',
      snapshot: { ...snapshot, pages: '6-8', planned_requests: 1, reused_steps: 17, reuse: { plan_id: 'old' } } } :
      url.endsWith('/full-readings/old') ? failed : url.endsWith('/full-readings')
        ? [{ id: 'old', state: 'failed', created_at: '2026-12-27T00:00:00Z' }] : []
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<FullReadingPanel bookId="book" openEssay={vi.fn()} />)
  await screen.findByText('История полных прочтений')
  fireEvent.click(screen.getByText('План'))
  fireEvent.click(await screen.findByText('Подготовить эссе вдвое длиннее'))
  await screen.findByText(/сохранённые шаги: 17/)
  const call = fetchMock.mock.calls.find(([url]) => url.endsWith('/prepare-final'))
  expect(JSON.parse(call![1]!.body as string)).toEqual({ pages: '6-8' })
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/launch'))).toBe(false)
})

it('показывает причину остановки без предложения повторить запрос', async () => {
  const plan = { id: 'plan', digest: 'digest', state: 'failed', error_code: 'reading_incomplete',
    snapshot: { context: [], parts: [], steps: [{ kind: 'merge' }], categories: [], model: 'gpt-6-luna',
      book_version: 1, reserve_usd: '0.01', goal: 'Цель', style: 'first_person', pages: '1-2' },
    progress: [{ position: 0, state: 'pending', validation_error: 'max_output_tokens' }] }
  vi.stubGlobal('fetch', vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () =>
    url.endsWith('/full-readings/plan') ? plan : url.endsWith('/full-readings')
      ? [{ id: 'plan', state: 'failed', created_at: '2026-12-27T00:00:00Z' }] : [] })))
  render(<FullReadingPanel bookId="book" openEssay={vi.fn()} />)
  await screen.findByText('История полных прочтений')
  fireEvent.click(screen.getByText('План'))
  await screen.findByText(/Ответ модели не завершён/)
  expect(screen.getByText(/Достигнут предел выходных токенов/)).toBeTruthy()
  expect(screen.queryByText('Продолжить')).toBeNull()
})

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
  await waitFor(() => expect(screen.queryByText('Обновить план с выбором')).toBeNull())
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
