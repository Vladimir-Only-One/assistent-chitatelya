import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { DateField } from './DateField'

afterEach(cleanup)

it('выбирает дату в календаре и закрывается', () => {
  const change = vi.fn()
  render(<DateField label="С даты" value="2026-12-27" onChange={change} />)
  fireEvent.click(screen.getByRole('button', { name: 'Календарь: С даты' }))
  const dialog = screen.getByRole('dialog')
  expect(dialog).toBeTruthy()
  const selected = dialog.querySelector('[aria-pressed="true"]')!
  expect(selected.textContent).toBe('27')
  fireEvent.click(selected)
  expect(change).toHaveBeenCalledWith('2026-12-27')
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('учитывает границы, переключает месяцы и сохраняет время', () => {
  const change = vi.fn()
  render(<DateField label="Дата" type="datetime-local" value="2026-12-27T14:35:12"
    min="2026-12-26" onChange={change} />)
  fireEvent.click(screen.getByRole('button', { name: 'Календарь: Дата' }))
  expect((screen.getByRole('button', { name: /25 декабря 2026/ }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Следующий месяц' }))
  fireEvent.click(screen.getByRole('button', { name: /, 5 января 2027/ }))
  expect(change).toHaveBeenCalledWith('2027-01-05T14:35:12')
})

it('закрывается по Escape и очищает значение', () => {
  const change = vi.fn()
  render(<DateField label="Дата" value="2026-12-27" onChange={change} />)
  const trigger = screen.getByRole('button', { name: 'Календарь: Дата' })
  fireEvent.click(trigger)
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  fireEvent.click(trigger)
  fireEvent.click(screen.getByRole('button', { name: 'Удалить' }))
  expect(change).toHaveBeenCalledWith('')
})

it('позволяет вводить части даты и сохраняет незавершённый ввод', () => {
  function Example() {
    const [value, setValue] = useState('2026-12-27')
    return <><DateField label="Дата" value={value} onChange={setValue} /><output>{value}</output></>
  }
  render(<Example />)
  const day = screen.getByRole('textbox', { name: 'Дата: день' }) as HTMLInputElement
  const month = screen.getByRole('textbox', { name: 'Дата: месяц' }) as HTMLInputElement
  const year = screen.getByRole('textbox', { name: 'Дата: год' }) as HTMLInputElement
  expect([day.value, month.value, year.value]).toEqual(['27', '12', '2026'])
  fireEvent.change(day, { target: { value: '31' } })
  fireEvent.change(month, { target: { value: '02' } })
  fireEvent.change(year, { target: { value: '2027' } })
  fireEvent.blur(day)
  expect(day.validationMessage).toBeTruthy()
  fireEvent.change(day, { target: { value: '28' } })
  expect(screen.getByText('2027-02-28')).toBeTruthy()
  expect(day.validationMessage).toBe('')
})

it('проверяет время и границы при ручном вводе', () => {
  const change = vi.fn()
  render(<DateField label="Дата" type="datetime-local" value="" min="2026-12-26" onChange={change} />)
  const part = (name: string) => screen.getByRole('textbox', { name: 'Дата: ' + name }) as HTMLInputElement
  for (const [name, value] of [['день', '25'], ['месяц', '12'], ['год', '2026'], ['час', '14'], ['минута', '35'], ['секунда', '12']]) {
    fireEvent.change(part(name), { target: { value } })
  }
  expect(part('день').validationMessage).toBeTruthy()
  fireEvent.change(part('день'), { target: { value: '27' } })
  expect(change).toHaveBeenLastCalledWith('2026-12-27T14:35:12')
})

it('переводит фокус между частями и показывает четырёхзначный год', () => {
  render(<DateField label="Дата" value="" onChange={vi.fn()} />)
  const day = screen.getByRole('textbox', { name: 'Дата: день' })
  const month = screen.getByRole('textbox', { name: 'Дата: месяц' })
  const year = screen.getByRole('textbox', { name: 'Дата: год' }) as HTMLInputElement
  fireEvent.change(day, { target: { value: '27' } })
  expect(document.activeElement).toBe(month)
  fireEvent.keyDown(month, { key: 'ArrowRight' })
  expect(document.activeElement).toBe(year)
  expect(year.maxLength).toBe(4)
  expect(year.placeholder).toBe('гггг')
})
