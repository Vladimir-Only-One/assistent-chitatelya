import { useState } from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { SpeakButton, VoicePanel } from './VoicePanel'
import { useVoice } from './useVoice'
import { wavBlob } from './capture'

const mocks = vi.hoisted(() => ({ start: vi.fn(), discard: vi.fn(), stop: vi.fn() }))
vi.mock('./capture', async importOriginal => ({
  ...await importOriginal<typeof import('./capture')>(), startCapture: mocks.start,
}))
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks() })

function Harness({ privateSession = false }: { privateSession?: boolean }) {
  const [text, setText] = useState('')
  const voice = useVoice('session', privateSession, value => setText(value))
  return <><VoicePanel voice={voice} privateSession={privateSession} active />
    <SpeakButton voice={voice} message="answer" />
    <label>Черновик<textarea value={text} onChange={e => setText(e.target.value)} /></label></>
}
function mockApi(enabled = false) {
  let settings = { enabled, version: 0, provider: 'fixture', max_bytes: 4096, max_seconds: 30,
    request_limit: 30, budget: 0, used_requests: 0, used_cost: 0 }
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    let data: unknown = {}
    if (url.endsWith('/settings') && init?.method === 'PUT') {
      settings = { ...settings, ...JSON.parse(init.body as string), version: settings.version + 1 }
      data = settings
    } else if (url.endsWith('/settings')) data = settings
    else if (url.endsWith('/clips')) data = []
    else if (url.includes('/transcribe?')) data = { text: 'Тестовая расшифровка', clip_id: null }
    else if (url.endsWith('/speech')) data = { engine: 'browser_local', text: 'Ответ' }
    return { ok: true, status: 200, json: async () => data }
  })
  vi.stubGlobal('fetch', fetchMock)
  mocks.stop.mockReturnValue(new Blob([new Uint8Array(100)], { type: 'audio/wav' }))
  mocks.start.mockResolvedValue({ stop: mocks.stop, discard: mocks.discard })
  return fetchMock
}
async function open() {
  fireEvent.click(screen.getByText('Голосовой режим'))
  await screen.findByText(/Провайдер локальный тестовый/)
}
async function record() {
  fireEvent.click(screen.getByLabelText('Согласен на локальную обработку следующей записи'))
  fireEvent.click(screen.getByText('Записать'))
  await screen.findByText('Идёт запись…')
}

it('не включает микрофон без согласия, отменяет запись без отправки', async () => {
  const fetchMock = mockApi()
  render(<Harness />); await open()
  expect(mocks.start).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Включить голосовой режим'))
  await screen.findByText('Записать')
  expect((screen.getByText('Записать') as HTMLButtonElement).disabled).toBe(true)
  await record()
  fireEvent.click(screen.getByText('Отменить запись'))
  expect(mocks.discard).toHaveBeenCalled()
  expect(fetchMock.mock.calls.some(([url]) => url.includes('/transcribe'))).toBe(false)
})

it('подтверждает отправку, возвращает редактируемый текст без отправки в беседу', async () => {
  const fetchMock = mockApi(true)
  render(<Harness privateSession />); await open(); await record()
  fireEvent.click(screen.getByText('Остановить запись'))
  expect(screen.queryByLabelText('Разрешаю сохранить аудио отдельно')).toBeNull()
  expect(fetchMock.mock.calls.some(([url]) => url.includes('/transcribe'))).toBe(false)
  fireEvent.click(screen.getByText('Подтвердить распознавание'))
  await waitFor(() => expect((screen.getByLabelText('Черновик') as HTMLTextAreaElement).value).toBe('Тестовая расшифровка'))
  fireEvent.change(screen.getByLabelText('Черновик'), { target: { value: 'Исправлено' } })
  const call = fetchMock.mock.calls.find(([url]) => url.includes('/transcribe?'))!
  expect(call[0]).toContain('private_session=true')
  expect(call[0]).not.toContain('retain_days')
  expect(fetchMock.mock.calls.some(([url]) => url.includes('/messages'))).toBe(false)
})

it('обрабатывает отказ микрофона и освобождает запись при уходе', async () => {
  mockApi(true)
  mocks.start.mockRejectedValueOnce(new DOMException('Denied', 'NotAllowedError'))
  const view = render(<Harness />); await open()
  fireEvent.click(screen.getByLabelText('Согласен на локальную обработку следующей записи'))
  fireEvent.click(screen.getByText('Записать'))
  await screen.findByText(/Доступ к микрофону запрещён/)
  await record()
  view.unmount()
  expect(mocks.discard).toHaveBeenCalled()
})

it('сохраняет аудио только после отдельного подтверждения', async () => {
  const fetchMock = mockApi(true)
  render(<Harness />); await open(); await record()
  fireEvent.click(screen.getByText('Остановить запись'))
  fireEvent.click(screen.getByLabelText('Разрешаю сохранить аудио отдельно'))
  fireEvent.change(screen.getByLabelText('Срок хранения'), { target: { value: '7' } })
  fireEvent.click(screen.getByText('Подтвердить распознавание'))
  await screen.findByText('Сохранить аудио на 7 дн.')
  expect(fetchMock.mock.calls.some(([url]) => url.includes('/clips?'))).toBe(false)
  fireEvent.click(screen.getByText('Сохранить аудио на 7 дн.'))
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.includes('/clips?') && url.includes('days=7'))).toBe(true))
})

it('озвучивает только локальным голосом и останавливает воспроизведение', async () => {
  const fetchMock = mockApi(true)
  const cancel = vi.fn(), speak = vi.fn()
  vi.stubGlobal('speechSynthesis', { getVoices: () => [{ localService: true, lang: 'ru-RU' }], cancel, speak })
  vi.stubGlobal('SpeechSynthesisUtterance', class { constructor(public text: string) {} })
  render(<Harness />); await open()
  fireEvent.click(screen.getByText('Озвучить ответ'))
  await screen.findByText('Остановить озвучивание')
  expect(speak).toHaveBeenCalledOnce()
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/speech'))).toBe(true)
  fireEvent.click(screen.getByText('Остановить озвучивание'))
  expect(cancel).toHaveBeenCalledOnce()
})

it('кодирует моно WAV без сохранения исходных буферов', async () => {
  const blob = wavBlob([new Float32Array([0, 1, -1])], 16000)
  expect(blob.type).toBe('audio/wav')
  expect(blob.size).toBe(50)
})

it('позволяет открыть список аудио при выключенном режиме', async () => {
  mockApi(false)
  render(<Harness />); await open()
  fireEvent.click(screen.getByText('Сохранённые аудиозаписи'))
  await screen.findByText('Сохранённых аудиозаписей нет.')
})

it('отменяет ожидающий запрос разрешения микрофона', async () => {
  mockApi(true)
  let signal: AbortSignal | undefined
  mocks.start.mockImplementationOnce((_seconds, _bytes, _limit, value: AbortSignal) => {
    signal = value
    return new Promise(() => undefined)
  })
  render(<Harness />); await open()
  fireEvent.click(screen.getByLabelText('Согласен на локальную обработку следующей записи'))
  fireEvent.click(screen.getByText('Записать'))
  await screen.findByText('Ожидаем разрешение микрофона…')
  fireEvent.click(screen.getByText('Отменить запись'))
  expect(signal?.aborted).toBe(true)
})
