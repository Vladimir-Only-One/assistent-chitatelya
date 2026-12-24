import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { Portrait } from './Portrait'
import { PortraitForm } from './PortraitForm'
import type { Item } from './types'

const now = '2026-12-25T10:00:00Z'
const existing: Item = {
  id: 'item-test', kind: 'belief', content: 'Вымышленная исходная позиция', origin: 'direct_statement',
  actuality: 'current', arguments: null, conditions: null, valid_from: null, valid_until: null, topic_id: null,
  version: 1, confirmation: 'unconfirmed', reviewed_at: null, created_at: now, updated_at: now, active: true,
  sources: [], links: [],
}

function response(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

function connect(handler: (path: string, method: string, body: Record<string, unknown> | null) => Response) {
  const mocked = vi.fn(async (path: string, init?: RequestInit) => handler(
    path, init?.method ?? 'GET', init?.body ? JSON.parse(String(init.body)) : null,
  ))
  vi.stubGlobal('fetch', mocked)
  return mocked
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('Мой портрет', () => {
  it('объясняет пустое состояние, сохраняет черновик при отказе и перечитывает успешную запись', async () => {
    let rows: Item[] = []
    let calls = 0
    const fetch = connect((path, method, body) => {
      if (path === '/api/interests') return response([])
      if (path === '/api/portrait?view=all') return response(rows)
      if (method === 'POST') {
        calls++
        if (calls === 1) return response({ error: { message: 'База временно недоступна.' } }, 503)
        const row = { ...existing, content: String(body?.content) }
        rows = [row]
        return response(row, 201)
      }
      return response(rows[0])
    })
    render(<Portrait />)
    expect(await screen.findByText('Портрет пока пуст. Добавьте первый элемент.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Новый элемент' }))
    const content = screen.getByLabelText('Содержание') as HTMLTextAreaElement
    fireEvent.change(content, { target: { value: 'Синтетический черновик' } })
    const save = screen.getByRole('button', { name: 'Сохранить элемент' })
    fireEvent.click(save)
    expect((await screen.findByRole('alert')).textContent).toBe('База временно недоступна.')
    expect(content.value).toBe('Синтетический черновик')
    fireEvent.click(save)
    expect(await screen.findByText('Элемент добавлен.')).toBeTruthy()
    expect(await screen.findByRole('button', { name: /Синтетический черновик/ })).toBeTruthy()
    expect(fetch.mock.calls.filter(([url]) => url === '/api/portrait?view=all')).toHaveLength(2)
  })

  it('показывает новую версию рядом с черновиком и сохраняет только после выбора пользователя', async () => {
    const saved = vi.fn()
    const versions: unknown[] = []
    connect((path, method, body) => {
      if (path === '/api/interests') return response([])
      if (method === 'PATCH') {
        versions.push(body?.version)
        if (versions.length === 1) return response({ error: { code: 'portrait_version_conflict', message: 'Запись обновилась.' } }, 409)
        return response({ ...existing, version: 3, content: body?.content })
      }
      return response({ ...existing, version: 2, content: 'Вымышленное изменение в другой вкладке' })
    })
    render(<PortraitForm item={existing} onSaved={saved} onCancel={() => undefined} />)
    const content = screen.getByLabelText('Содержание') as HTMLTextAreaElement
    fireEvent.change(content, { target: { value: 'Мой вымышленный черновик' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить элемент' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Загрузить актуальную версию' }))
    expect(await screen.findByText('Вымышленное изменение в другой вкладке')).toBeTruthy()
    expect(content.value).toBe('Мой вымышленный черновик')
    expect(versions).toEqual([1])
    fireEvent.click(screen.getByRole('button', { name: 'Оставить мой черновик' }))
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить элемент' }))
    await waitFor(() => expect(saved).toHaveBeenCalledWith(expect.objectContaining({ version: 3, content: 'Мой вымышленный черновик' })))
    expect(versions).toEqual([1, 2])
  })

  it('загружает реплики только после явного выбора диалога и передаёт ссылку без копии текста', async () => {
    let payload: Record<string, unknown> | null = null
    const fetch = connect((path, method, body) => {
      if (path === '/api/interests') return response([])
      if (path === '/api/dialogs') return response([{ id: 'dialog-test', title: 'Вымышленный диалог' }])
      if (path === '/api/dialogs/dialog-test/messages') return response({ messages: [{ id: 'message-test', role: 'user', content: 'Вымышленная исходная реплика' }] })
      if (method === 'POST') { payload = body; return response(existing, 201) }
      return response([])
    })
    const saved = vi.fn()
    render(<PortraitForm onSaved={saved} onCancel={() => undefined} />)
    expect(fetch.mock.calls.every(([path]) => !path.startsWith('/api/dialogs'))).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Выбрать реплику из диалога' }))
    await screen.findByRole('option', { name: 'Вымышленный диалог' })
    expect(fetch.mock.calls.some(([path]) => path.endsWith('/messages'))).toBe(false)
    fireEvent.change(screen.getByLabelText('Диалог-источник'), { target: { value: 'dialog-test' } })
    fireEvent.click(await screen.findByRole('button', { name: /Вымышленная исходная реплика/ }))
    fireEvent.change(screen.getByLabelText('Содержание'), { target: { value: 'Элемент из выбранной реплики' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить элемент' }))
    await waitFor(() => expect(saved).toHaveBeenCalled())
    expect(payload).toMatchObject({ sources: [{ kind: 'message', message_id: 'message-test' }] })
    expect(JSON.stringify(payload)).not.toContain('Вымышленная исходная реплика')
  })
})
