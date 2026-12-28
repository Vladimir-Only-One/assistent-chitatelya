import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AccessGate } from './AccessGate'
import { api, setCsrfToken } from './api'

function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
}
afterEach(() => { cleanup(); setCsrfToken(null); vi.unstubAllGlobals() })

it('показывает вход, передаёт CSRF при выходе и скрывает кабинет', async () => {
  const fetcher = vi.fn(async (path: string) => {
    if (path === '/api/auth/session' || path === '/api/auth/logout') return json({ mode: 'cloud', authenticated: false, csrf: null })
    if (path === '/api/auth/login') return json({ mode: 'cloud', authenticated: true, csrf: 'test-csrf' })
    return json({})
  })
  vi.stubGlobal('fetch', fetcher)
  render(<AccessGate><p>Закрытые данные</p></AccessGate>)
  const field = await screen.findByLabelText('Пароль владельца')
  expect(screen.queryByText('Закрытые данные')).toBeNull()
  fireEvent.change(field, { target: { value: 'test password' } })
  fireEvent.click(screen.getByRole('button', { name: 'Войти' }))
  await screen.findByText('Закрытые данные')
  await api('/test', { method: 'POST', body: {} })
  const mutation = fetcher.mock.calls.find(call => call[0] === '/api/test') as unknown as [string, RequestInit]
  expect(new Headers(mutation[1].headers).get('X-CSRF-Token')).toBe('test-csrf')
  fireEvent.click(screen.getByRole('button', { name: 'Выйти из кабинета' }))
  await screen.findByLabelText('Пароль владельца')
  expect(screen.queryByText('Закрытые данные')).toBeNull()
})

it('скрывает кабинет при истечении сессии', async () => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => path === '/api/auth/session'
    ? json({ mode: 'cloud', authenticated: true, csrf: 'token' }) : json({}, 401)))
  render(<AccessGate><p>Закрытые данные</p></AccessGate>)
  await screen.findByText('Закрытые данные')
  await api('/private').catch(() => undefined)
  await waitFor(() => expect(screen.queryByText('Закрытые данные')).toBeNull())
  expect(screen.getByLabelText('Пароль владельца')).toBeTruthy()
})
