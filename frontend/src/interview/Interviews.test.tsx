import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { Candidates } from './Candidates'
import { Conversation, Interviews } from './Interviews'
import type { Candidate, ConversationView, Session } from './types'

const session: Session = {
  id: 'test-interview', mode: 'interview', use_portrait: true, goal: null, status: 'active', version: 1,
  opening: 'С чего начнём?', updated_at: '2026-12-25T10:00:00Z', pending_permission: null, current_topic: null,
}
const settings = { provider: 'fixture', max_chars: 1000, max_attempts: 3 }

function response(data: unknown, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

function connect(handler: (path: string, method: string, body: Record<string, unknown> | null) => Response) {
  const mocked = vi.fn(async (path: string, init?: RequestInit) => handler(
    path, init?.method ?? 'GET', init?.body ? JSON.parse(String(init.body)) : null,
  ))
  vi.stubGlobal('fetch', mocked)
  return mocked
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает сценарий до запуска и передаёт цель свободной беседы', async () => {
  const fetch = connect((path, method, body) => {
    if (path.endsWith('/settings')) return response(settings)
    if (method === 'POST') return response({ session: { ...session, mode: 'free', scenario: body?.scenario },
      messages: [], operations: [], scenario_events: [], reflections: [] }, 201)
    return response([])
  })
  render(<Interviews />)
  await screen.findByText(/Локальный тестовый собеседник/)
  fireEvent.change(screen.getByLabelText('Режим'), { target: { value: 'free' } })
  fireEvent.change(screen.getByLabelText('Сценарий'), { target: { value: 'argument' } })
  expect(screen.getByText('Уточнение тезиса, оснований и возможных возражений.')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Цель разговора'), { target: { value: 'Выбор решения' } })
  fireEvent.click(screen.getByLabelText('Я ознакомился с условиями режима'))
  fireEvent.click(screen.getByRole('button', { name: 'Начать беседу' }))
  await screen.findByRole('button', { name: 'Завершить беседу' })
  const call = fetch.mock.calls.find(([path, init]) => path === '/api/interviews' && init?.method === 'POST')!
  expect(JSON.parse(String(call[1]?.body))).toMatchObject({ mode: 'free', scenario: 'argument', goal: 'Выбор решения', use_portrait: false })
})

it('меняет тему с сохранением истории, сохраняет запись и завершает свободную беседу', async () => {
  const initial: ConversationView = { session: { ...session, mode: 'free', scenario: 'inquiry', goal: 'Вопрос' },
    messages: [], operations: [], scenario_events: [], reflections: [] }
  const fetch = connect((path, method, body) => {
    if (path.endsWith('/scenario')) return response({ ...initial, session: { ...initial.session, scenario: body?.scenario, goal: body?.goal } })
    if (path.endsWith('/reflections')) return response({ ...initial, session: { ...initial.session, scenario: 'debate', goal: 'Новая тема' },
      reflections: [{ id: 'r', kind: 'question', content: 'Почему?', created_at: session.updated_at }] })
    if (path.endsWith('/complete')) return response({ ...initial, session: { ...initial.session, status: 'completed' } })
    if (path.endsWith('/reopen')) return response(initial)
    return response([])
  })
  function Harness() {
    const [view, setView] = useState(initial)
    return <Conversation view={view} settings={{ ...settings, provider: 'fixture' }} show={setView}
      remove={async () => {}} onGone={() => {}} />
  }
  render(<Harness />)
  fireEvent.click(screen.getByRole('button', { name: 'Сменить тему или сценарий' }))
  fireEvent.change(screen.getByLabelText('Новый сценарий'), { target: { value: 'debate' } })
  fireEvent.change(screen.getByLabelText('Новая тема или цель'), { target: { value: 'Новая тема' } })
  fireEvent.click(screen.getByRole('button', { name: 'Применить тему' }))
  await screen.findByText('Тема сохранена.')
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить вопрос или размышление' }))
  fireEvent.change(screen.getByLabelText('Текст записи'), { target: { value: 'Почему?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await screen.findByText('Почему?')
  fireEvent.click(screen.getByRole('button', { name: 'Завершить беседу' }))
  await screen.findByText('Беседа завершена. История сохранена.')
  fireEvent.click(screen.getByRole('button', { name: 'Открыть беседу' }))
  await screen.findByLabelText('Ваша реплика')
  expect(fetch.mock.calls.some(([path]) => path.endsWith('/scenario'))).toBe(true)
})

it('завершает обсуждение отдельно от паузы и открывает сохранённую историю', async () => {
  const initial: ConversationView = {
    session: { ...session, is_discussion: true },
    messages: [{ id: 'm', role: 'user', content: 'Моя реплика', turn: 1, operation_id: null, created_at: session.updated_at }],
    operations: [],
  }
  const fetch = connect((path, method) => {
    if (path.endsWith('/candidates')) return response([])
    if (method === 'POST' && path.endsWith('/complete')) return response({ ...initial, session: { ...initial.session, status: 'completed' } })
    if (method === 'POST' && path.endsWith('/reopen')) return response(initial)
    return response({})
  })
  function Harness() {
    const [view, setView] = useState(initial)
    return <Conversation view={view} settings={{ ...settings, provider: 'fixture' }} show={setView}
      remove={async () => {}} onGone={() => {}} />
  }
  render(<Harness />)
  fireEvent.click(screen.getByRole('button', { name: 'Завершить обсуждение' }))
  await screen.findByText('Обсуждение завершено. История сохранена.')
  expect(screen.getByText('Моя реплика')).toBeTruthy()
  expect(screen.queryByLabelText('Ваша реплика')).toBeNull()
  expect(fetch.mock.calls.some(([path]) => path.endsWith('/pause'))).toBe(false)
  expect(fetch.mock.calls.some(([path]) => path === '/api/discussion/sessions/test-interview/complete')).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Открыть обсуждение' }))
  await screen.findByLabelText('Ваша реплика')
  expect(screen.getByText('Моя реплика')).toBeTruthy()
  expect(fetch.mock.calls.some(([path]) => path === '/api/discussion/sessions/test-interview/reopen')).toBe(true)
})

it('требует подтвердить режим, выключает портрет по умолчанию в свободном режиме и закрывает приватный', async () => {
  const submitted: unknown[] = []
  const fetch = connect((path, method, body) => {
    if (path.endsWith('/settings')) return response(settings)
    if (method === 'POST') {
      submitted.push(body)
      return response({ session: { ...session, mode: body?.mode, use_portrait: body?.use_portrait }, messages: [], operations: [] }, 201)
    }
    return method === 'DELETE' ? response(null, 204) : response([])
  })
  render(<Interviews />)
  await screen.findByText(/Локальный тестовый собеседник/)
  const mode = screen.getByLabelText('Режим')
  const begin = screen.getByRole('button', { name: 'Начать беседу' }) as HTMLButtonElement
  expect(begin.disabled).toBe(true)
  fireEvent.change(mode, { target: { value: 'free' } })
  expect((screen.getByLabelText('Использовать подходящие элементы портрета') as HTMLInputElement).checked).toBe(false)
  fireEvent.change(mode, { target: { value: 'private' } })
  expect(screen.queryByLabelText('Использовать подходящие элементы портрета')).toBeNull()
  expect(screen.getByText(/используют локальный тестовый адаптер/)).toBeTruthy()
  fireEvent.click(screen.getByLabelText('Я ознакомился с условиями режима'))
  fireEvent.click(begin)
  fireEvent.click(await screen.findByRole('button', { name: 'Завершить приватную беседу' }))
  fireEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
  expect(await screen.findByText('Приватная беседа завершена.')).toBeTruthy()
  expect(submitted).toEqual([{ mode: 'private', goal: '', use_portrait: false, acknowledged: true, request_key: expect.any(String) }])
  expect(fetch.mock.calls.some(([path, args]) => path.endsWith('?private_session=true') && args?.method === 'DELETE')).toBe(true)
})

it('сохраняет черновик при ошибке, повторяет исходную реплику и ждёт выбора темы', async () => {
  const text = 'Вымышленная реплика'
  const bodies: Record<string, unknown>[] = []
  const messages = [{ id: 'user-test', role: 'user', content: text }]
  const failed = { id: 'op-test', status: 'failed', message_id: 'user-test', error_code: 'llm_network' }
  connect((path, method, body) => {
    if (path.endsWith('/settings')) return response(settings)
    if (path.endsWith('/candidates') || (path === '/api/interviews' && method === 'GET')) return response([])
    if (path.endsWith('/topic')) return response({ session: { ...session, version: 3 }, messages, operations: [] })
    if (path.endsWith('/messages')) {
      bodies.push(body!)
      if (bodies.length === 1) return response({ error: { code: 'llm_network', message: 'Сеть временно недоступна.' } }, 502)
      return response({ session: { ...session, version: 2, pending_permission: { label: 'Две темы', sensitive: false } },
        messages, operations: [failed, { ...failed, id: 'success', status: 'succeeded', request_key: body?.request_key }] })
    }
    if (path === '/api/interviews') return response({ session, messages: [], operations: [] }, 201)
    return response({ session, messages, operations: [{ ...failed, request_key: bodies[0]?.request_key }] })
  })
  render(<Interviews />)
  await screen.findByText(/Локальный тестовый собеседник/)
  fireEvent.click(screen.getByLabelText('Я ознакомился с условиями режима'))
  fireEvent.click(screen.getByRole('button', { name: 'Начать беседу' }))
  const draft = await screen.findByLabelText('Ваша реплика') as HTMLTextAreaElement
  fireEvent.change(draft, { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
  expect(await screen.findByText('Сеть временно недоступна.')).toBeTruthy()
  expect(draft.value).toBe(text)
  fireEvent.click(await screen.findByRole('button', { name: 'Повторить запрос' }))
  const decline = await screen.findByRole('button', { name: 'Отказаться от темы' })
  expect((screen.getByRole('button', { name: 'Отправить' }) as HTMLButtonElement).disabled).toBe(true)
  expect(draft.value).toBe('')
  expect(bodies[1]).toEqual({ request_key: expect.any(String), retry_of: 'op-test' })
  fireEvent.click(decline)
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Отказаться от темы' })).toBeNull())
})

it('показывает исходную реплику и сохраняет правку при конфликте до явного принятия', async () => {
  const candidate: Candidate = {
    id: 'candidate-test', version: 1, status: 'pending', evidence: [{ id: 'source', content: 'Вымышленное основание' }],
    proposal: { content: 'Предложение', kind: 'belief', origin: 'hypothesis', conditions: null,
      valid_from: null, valid_until: null, clarification: null, target_id: 'target-test', target_version: 1 },
  }
  let version = 1
  const sent: unknown[] = []
  connect((path, method, body) => {
    if (path.endsWith('/candidates')) return response([candidate])
    if (method === 'POST') {
      sent.push(body)
      if (sent.length === 1) {
        version = 2
        return response({ error: { code: 'interview_source_conflict', message: 'Элемент портрета изменился.' } }, 409)
      }
      return response({ ...candidate, status: 'accepted', version: 2 })
    }
    return response({ id: 'target-test', version, kind: 'belief', origin: 'direct_statement', content: 'Предыдущая позиция' })
  })
  render(<Candidates sessionId="test-interview" revision={1} />)
  expect(await screen.findByText('Вымышленное основание')).toBeTruthy()
  expect((screen.getByRole('button', { name: 'Принять' }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Изменить' }))
  const draft = screen.getByLabelText('Формулировка') as HTMLTextAreaElement
  fireEvent.change(draft, { target: { value: 'Вымышленная правка' } })
  expect(sent).toHaveLength(0)
  const comparison = screen.getByRole('button', { name: /Показать текущий элемент/ })
  fireEvent.click(comparison)
  await screen.findByText(/Текущая версия 1/)
  const accept = screen.getByRole('button', { name: 'Принять с правками' })
  fireEvent.click(accept)
  await screen.findByText('Элемент портрета изменился.')
  expect(draft.value).toBe('Вымышленная правка')
  fireEvent.click(comparison)
  fireEvent.click(await screen.findByRole('button', { name: 'Уточнить эту версию' }))
  fireEvent.click(accept)
  expect(await screen.findByText('Принято в портрет')).toBeTruthy()
  expect(sent[1]).toMatchObject({ version: 1, decision: 'accept', target_version: 2, content: 'Вымышленная правка' })
})
