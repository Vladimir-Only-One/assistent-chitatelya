import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { Recommendations } from './Recommendations'
import type { Entry, Run, Settings } from './types'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const response = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })
const entry: Entry = {
  id: 'entry', target_kind: 'book', target_id: 'book', title: 'Маяк', available: true, insufficient: false,
  reasons: [{ kind: 'book', id: 'book', label: 'Маяк', basis: 'goal', context: null }],
  state: 'none', decision_version: 0, decision_reason: '',
}
function mockApi() {
  let settings: Settings = { use_interests: false, use_portrait: false, interest_ids: [], version: 0 }
  let run: Run | null = null
  let decision = { ...entry }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/settings') && init?.method === 'PUT') {
      settings = { ...JSON.parse(init.body as string), version: settings.version + 1 }
      return response(settings)
    }
    if (url.endsWith('/settings')) return response(settings)
    if (url.endsWith('/interests')) return response([])
    if (url.endsWith('/latest')) return response(run)
    if (url.endsWith('/decisions')) return response(decision.state === 'none' ? [] : [decision])
    if (url.endsWith('/runs')) {
      run = { id: 'run', goal: JSON.parse(init!.body as string).goal, settings, created_at: '',
        items: [decision].filter(x => x.state !== 'rejected') }
      return response(run, 201)
    }
    if (url.endsWith('/decision')) {
      const body = JSON.parse(init!.body as string)
      decision = { ...decision, state: body.state, decision_reason: body.reason, decision_version: decision.decision_version + 1 }
      if (run) run = { ...run, items: [decision].filter(x => x.state !== 'rejected') }
      return response(run)
    }
    return response([])
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

it('требует явного подбора и сохраняет настройки контекста', async () => {
  const fetchMock = mockApi()
  render(<Recommendations openSource={vi.fn()} />)
  await waitFor(() => expect(screen.queryByText('Загрузка…')).toBeNull())
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/runs'))).toBe(false)
  fireEvent.click(screen.getByLabelText('Учитывать разрешённые элементы портрета'))
  fireEvent.change(screen.getByLabelText('Цель чтения'), { target: { value: 'Маяк' } })
  expect((screen.getByText('Подобрать') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByText('Сохранить настройки'))
  await waitFor(() => expect((screen.getByText('Подобрать') as HTMLButtonElement).disabled).toBe(false))
  fireEvent.click(screen.getByText('Подобрать'))
  await screen.findByText(/Совпадение с целью/)
  expect(fetchMock.mock.calls.some(([url, init]) => url.endsWith('/runs') && init?.method === 'POST')).toBe(true)
})

it('открывает источник, отклоняет предложение и отменяет отказ', async () => {
  mockApi()
  const open = vi.fn()
  render(<Recommendations openSource={open} />)
  fireEvent.change(await screen.findByLabelText('Цель чтения'), { target: { value: 'Маяк' } })
  fireEvent.click(screen.getByText('Подобрать'))
  const card = (await screen.findByRole('heading', { name: 'Маяк' })).closest('article')!
  fireEvent.click(within(card).getByText('Открыть источник'))
  expect(open).toHaveBeenCalledWith('book', 'book')
  fireEvent.click(within(card).getByText('Отклонить'))
  fireEvent.change(within(card).getByLabelText(/Причина отказа/), { target: { value: 'Уже прочитано' } })
  fireEvent.click(within(card).getByText('Подтвердить отказ'))
  await screen.findByText('Причина решения · Уже прочитано')
  fireEvent.click(screen.getByText('Отменить отказ'))
  await waitFor(() => expect(screen.queryByText('Отменить отказ')).toBeNull())
})
