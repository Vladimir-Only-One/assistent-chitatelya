import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { Interests } from './Interests'
import type { Topic } from './types'

const now = '2026-12-24T11:00:00Z'
const philosophy: Topic = {
  id: 'philosophy', name: 'Философия', parent_id: null, source: 'catalog', version: 0,
  preference: null, created_at: now, updated_at: now,
}
const path = '/api/interests'

function response(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
}

function connect(handler: (url: string, method: string, body: Record<string, unknown> | null) => Response) {
  const mocked = vi.fn(async (url: string, init?: RequestInit) => handler(
    url, init?.method ?? 'GET', init?.body ? JSON.parse(String(init.body)) : null,
  ))
  vi.stubGlobal('fetch', mocked)
  return mocked
}

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('Карта интересов', () => {
  it('показывает неизвестное отношение, сохраняет мотивы отдельно и перечитывает список', async () => {
    let rows = [philosophy]
    const fetch = connect((url, method, body) => {
      if (url === path) return response(rows)
      if (method === 'PUT') {
        expect(body).toEqual({ version: 0, status: 'not_interested', motives: ['критическое изучение', 'любопытство'], note: 'Вымышленная заметка' })
        const updated: Topic = { ...philosophy, version: 1, preference: {
          status: 'not_interested', motives: ['критическое изучение', 'любопытство'], note: 'Вымышленная заметка', created_at: now, updated_at: now,
        } }
        rows = [updated]
        return response(updated)
      }
      return response([])
    })
    render(<Interests />)
    const entry = await screen.findByRole('button', { name: /Философия Не исследовано/ })
    fireEvent.click(entry)
    const status = screen.getByLabelText('Отношение к теме') as HTMLSelectElement
    expect(status.value).toBe('unexplored')
    expect(within(status).getByRole('option', { name: 'Не обсуждать' })).toBeTruthy()
    fireEvent.change(status, { target: { value: 'not_interested' } })
    fireEvent.change(screen.getByLabelText('Мотивы'), { target: { value: ' критическое изучение \nлюбопытство' } })
    fireEvent.change(screen.getByLabelText('Заметка'), { target: { value: 'Вымышленная заметка' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить отношение' }))
    expect(await screen.findByText('Отношение сохранено.')).toBeTruthy()
    expect(await screen.findByRole('button', { name: /Философия Пока неинтересно/ })).toBeTruthy()
    expect(fetch.mock.calls.filter(([url]) => url === path)).toHaveLength(2)
  })

  it('сохраняет черновик после ошибки и позволяет повторить сохранение', async () => {
    let attempts = 0
    connect((url, method, body) => {
      if (url === path) return response([philosophy])
      if (method === 'PUT' && ++attempts === 1) return response({ error: { message: 'База временно недоступна.' } }, 503)
      return response({ ...philosophy, version: 1, preference: { ...body, created_at: now, updated_at: now } })
    })
    render(<Interests />)
    fireEvent.click(await screen.findByRole('button', { name: /Философия Не исследовано/ }))
    const note = screen.getByLabelText('Заметка') as HTMLTextAreaElement
    fireEvent.change(note, { target: { value: 'Черновик в вымышленном сценарии' } })
    const save = screen.getByRole('button', { name: 'Сохранить отношение' })
    fireEvent.click(save)
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'База временно недоступна. ')
    expect(note.value).toBe('Черновик в вымышленном сценарии')
    fireEvent.click(save)
    expect(await screen.findByText('Отношение сохранено.')).toBeTruthy()
    expect(attempts).toBe(2)
  })

  it('не перезаписывает новую версию до явного выбора пользователя', async () => {
    let changed = false
    const latest: Topic = { ...philosophy, version: 2, preference: {
      status: 'do_not_discuss', note: 'Данные другой вкладки', motives: [], created_at: now, updated_at: now,
    } }
    const versions: unknown[] = []
    connect((url, method, body) => {
      if (url === path) return response([changed ? latest : philosophy])
      if (method === 'PUT') {
        versions.push(body?.version)
        if (!changed) {
          changed = true
          return response({ error: { code: 'interest_version_conflict', message: 'Версия изменилась.' } }, 409)
        }
      }
      return response({ ...latest, version: 3, preference: { ...latest.preference, note: body?.note } })
    })
    render(<Interests />)
    fireEvent.click(await screen.findByRole('button', { name: /Философия Не исследовано/ }))
    const note = screen.getByLabelText('Заметка') as HTMLTextAreaElement
    fireEvent.change(note, { target: { value: 'Мой вымышленный черновик' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить отношение' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Загрузить актуальную версию' }))
    expect(await screen.findByText('Данные другой вкладки')).toBeTruthy()
    expect(note.value).toBe('Мой вымышленный черновик')
    expect(versions).toEqual([0])
    fireEvent.click(screen.getByRole('button', { name: 'Оставить мой черновик' }))
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить отношение' }))
    await waitFor(() => expect(versions).toEqual([0, 2]))
  })

  it('создаёт поднаправление по выбранному родителю и находит его поиском', async () => {
    let rows = [philosophy]
    connect((url, method, body) => {
      if (url === path) return response(rows)
      if (method === 'POST') {
        expect(body).toEqual({ name: 'Конфликт долга и сострадания', parent_id: philosophy.id })
        const personal: Topic = { ...philosophy, id: 'subtopic', name: String(body?.name), parent_id: philosophy.id, source: 'personal', version: 1 }
        rows = [...rows, personal]
        return response(personal, 201)
      }
      return response([])
    })
    render(<Interests />)
    fireEvent.click(await screen.findByRole('button', { name: /Философия Не исследовано/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Добавить поднаправление' }))
    expect((screen.getByLabelText('Родительская область') as HTMLSelectElement).value).toBe(philosophy.id)
    fireEvent.change(screen.getByLabelText('Название темы'), { target: { value: 'Конфликт долга и сострадания' } })
    fireEvent.click(screen.getByRole('button', { name: 'Добавить тему' }))
    expect(await screen.findByText('Тема добавлена.')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Поиск по названию'), { target: { value: 'сострадания' } })
    const list = screen.getByRole('list', { name: 'Список тем' })
    expect(within(list).getByRole('button', { name: /Конфликт долга и сострадания/ })).toBeTruthy()
    expect(within(list).queryByRole('button', { name: /Философия/ })).toBeNull()
  })
})
