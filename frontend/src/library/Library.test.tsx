import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { Library } from './Library'
import type { BookDetail } from './types'

const book: BookDetail = {
  id: 'book-test', title: 'Вымышленная книга', author: 'Автор', edition: null, language: 'ru',
  format: 'txt', original_name: 'test.txt', size_bytes: 15000, sha256: 'test', status: 'ready',
  error_code: null, version: 1, source_metadata: {}, updated_at: '2026-12-25T10:00:00Z',
  sections: [{ id: 'section-test', position: 0, heading: null, page_number: null, chars: 15000 }],
}

function response(data: unknown, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
}

const noUsage = { completed: 0, unknown: 0, pending: 0, history_count: 0, page: 0, page_size: 50,
  accounted_usd: '0', provisional_usd: '0', estimated_usd: null, missing_estimates: 0, history: [] }

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('показывает структуру, читает текст частями и удаляет после подтверждения', async () => {
  let present = true
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    calls.push(path)
    if (path.includes('/usage?')) return response(noUsage)
    if (path.endsWith('/settings')) return response({ max_bytes: 102400 })
    if (init?.method === 'DELETE') { present = false; return response(null, 204) }
    if (path.startsWith('/api/books?')) return response(present ? [book] : [])
    if (path.endsWith('/work')) return response([])
    if (path.endsWith('/readings')) return response([])
    if (path.endsWith('/full-readings/chapters')) return response(book.sections)
    if (path.endsWith('/impact')) return response([{ id: 'comparison', topic: 'Сравнение выбора', status: 'confirmed' }])
    if (path.includes('/sections/')) {
      const offset = path.includes('offset=12000') ? 12000 : 0
      return response({ ...book.sections[0], offset, content: offset ? 'Конец' : 'а'.repeat(12000) })
    }
    return response(book)
  }))
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: /Вымышленная книга/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Раздел 1' }))
  await screen.findByText(/Позиция 0 из 15000/)
  fireEvent.click(screen.getByRole('button', { name: 'Далее' }))
  await screen.findByText('Конец')
  expect(calls.some(path => path.includes('offset=12000&page=true'))).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Назад' }))
  await screen.findByText(/Позиция 0 из 15000/)
  expect(calls.filter(path => path.includes('offset=0&page=true')).length).toBeGreaterThan(1)
  fireEvent.click(screen.getByRole('button', { name: 'Удалить книгу' }))
  await screen.findByText('Сравнение выбора')
  expect(calls.some(path => path.includes('DELETE'))).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Подтвердить удаление' }))
  await screen.findByText('Книга удалена.')
  await waitFor(() => expect(screen.queryByRole('button', { name: /Вымышленная книга/ })).toBeNull())
})

it('сохраняет черновик метаданных при конфликте версии', async () => {
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (path.includes('/usage?')) return response(noUsage)
    if (path.endsWith('/settings')) return response({ max_bytes: 102400 })
    if (path.endsWith('/work')) return response([])
    if (path.endsWith('/readings')) return response([])
    if (path.endsWith('/full-readings/chapters')) return response(book.sections)
    if (init?.method === 'PATCH') return response({ error: { code: 'book_version', message: 'Версия изменилась.' } }, 409)
    return response(path.startsWith('/api/books?') ? [book] : book)
  }))
  render(<Library />)
  fireEvent.click(await screen.findByRole('button', { name: /Вымышленная книга/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Редактировать метаданные' }))
  const fields = screen.getAllByLabelText('Название', { selector: 'input' }) as HTMLInputElement[]
  const editTitle = fields[1]
  fireEvent.change(editTitle, { target: { value: 'Мой черновик' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
  await screen.findByText('Версия изменилась.')
  expect(editTitle.value).toBe('Мой черновик')
})
