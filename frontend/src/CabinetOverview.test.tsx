import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { CabinetOverview } from './CabinetOverview'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает книги владельца и открывает выбранную книгу', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify([
    { id: 'book-1', title: 'Маяк', author: 'Автор', status: 'ready' },
  ]), { status: 200 })))
  const openBook = vi.fn()
  render(<CabinetOverview openBook={openBook} openLibrary={vi.fn()} openPortrait={vi.fn()} openHistory={vi.fn()} />)
  await screen.findByRole('heading', { name: 'Маяк' })
  fireEvent.click(screen.getByRole('button', { name: 'Открыть книгу' }))
  expect(openBook).toHaveBeenCalledWith('book-1')
})
