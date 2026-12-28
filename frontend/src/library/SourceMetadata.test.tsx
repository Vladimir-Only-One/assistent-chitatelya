import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { SourceMetadata } from './SourceMetadata'
import { metadataLabel, metadataValue } from './metadataLocalization'

afterEach(cleanup)

it('показывает русские подписи и сохраняет неизвестные поля и текст', () => {
  const metadata = { title: 'The Book', creator: 'A. Writer', date: '2025', language: 'ru',
    publisher: 'Press', description: 'Original description', identifier: 'id-1', subject: 'History',
    rights: 'All rights', contributor: 'Editor', format: 'EPUB', custom: 'Custom value' }
  const before = JSON.stringify(metadata)
  render(<SourceMetadata metadata={metadata} />)
  const details = screen.getByText('Метаданные исходного файла').parentElement!
  for (const label of ['Название', 'Автор', 'Дата', 'Язык', 'Издательство', 'Описание',
    'Идентификатор', 'Тематика', 'Права', 'Участник', 'Формат', 'custom']) {
    expect(within(details).getByText(label)).toBeTruthy()
  }
  for (const value of ['The Book', 'A. Writer', '2025', 'Русский', 'Press', 'Original description', 'Custom value']) {
    expect(within(details).getByText(value)).toBeTruthy()
  }
  expect(JSON.stringify(metadata)).toBe(before)
  expect(metadataLabel('constructor')).toBe('constructor')
})

it('локализует языковые коды и региональные варианты, сохраняя неизвестные', () => {
  for (const [code, name] of Object.entries({ ru: 'Русский', en: 'Английский', de: 'Немецкий',
    fr: 'Французский', rus: 'Русский', 'ru-RU': 'Русский (Россия)', 'de_DE': 'Немецкий (Германия)' })) {
    expect(metadataValue('language', code)).toBe(name)
  }
  expect(metadataValue('language', 'zz')).toBe('zz')
  expect(metadataValue('language', 'unknown language')).toBe('unknown language')
  expect(metadataValue('title', 'en')).toBe('en')
})

it('сохраняет год и неизвестные даты, форматирует корректную полную дату', () => {
  expect(metadataValue('date', '2025')).toBe('2025')
  expect(metadataValue('date', '2024-02-29')).toBe('29.02.2024')
  expect(metadataValue('date', '2025-02-29')).toBe('2025-02-29')
  expect(metadataValue('date', '2025-01-02T10:00:00Z')).toBe('2025-01-02T10:00:00Z')
  expect(metadataValue('date', 'около 1900')).toBe('около 1900')
})

it('не создаёт пустой блок для книги без метаданных', () => {
  const { container } = render(<SourceMetadata metadata={{}} />)
  expect(container.querySelector('details')).toBeNull()
})
