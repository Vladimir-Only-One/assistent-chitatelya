import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it.each(['local', 'cloud'] as const)('shows the local badge only in local mode: %s', async mode => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => new Response(JSON.stringify(
    path === '/api/auth/session'
      ? { mode, authenticated: true, csrf: mode === 'cloud' ? 'test-csrf' : null }
      : path === '/api/books' ? []
      : { ready: true, database: true, schema: true, worker: true, llm_configured: false }
  ), { headers: { 'Content-Type': 'application/json' } })))
  render(<App />)
  await screen.findByRole('heading', { name: 'Ассистент читателя' })
  expect(Boolean(screen.queryByText('Локальная проверка'))).toBe(mode === 'local')
})

it('opens the shared demo without a password and warns about shared data', async () => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => new Response(JSON.stringify(
    path === '/api/auth/session' ? { mode: 'demo', authenticated: true, csrf: 'test-csrf' }
      : path === '/api/books' ? [] : { ready: true, database: true, schema: true, worker: true }
  ), { headers: { 'Content-Type': 'application/json' } })))
  render(<App />)
  expect(await screen.findByText(/Публичный тестовый кабинет/)).toBeTruthy()
  expect(screen.queryByLabelText('Пароль владельца')).toBeNull()
  expect(screen.queryByText('Локальная проверка')).toBeNull()
})
