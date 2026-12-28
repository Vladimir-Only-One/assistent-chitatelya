import { useEffect, useRef, useState } from 'react'
import { api, apiFetch, ApiError, errorText } from '../api'
import { bookErrors, statusLabels, type Book, type BookDetail, type BookFormat, type Section, type SectionText } from './types'
import { WorkPanel } from './WorkPanel'
import { ReadingPanel } from './ReadingPanel'
import { FullReadingPanel } from './FullReadingPanel'
import { ReadingPrivacy } from './ReadingPrivacy'
import { RealReadingPrivacy } from './RealReadingPrivacy'
import { OpenAIUsage, UnlinkedUsage } from './OpenAIUsage'
import { SourceMetadata } from './SourceMetadata'
import './library.css'

function message(error: unknown) {
  return error instanceof ApiError ? bookErrors[error.code ?? ''] ?? error.message : errorText(error)
}

export type LibrarySource = { book: string; essay?: string; section?: string; offset?: number }

export function Library({ source, openPortrait }: { source?: LibrarySource; openPortrait?: (id: string) => void }) {
  const [books, setBooks] = useState<Book[]>([])
  const [selected, setSelected] = useState<string | undefined>(source?.book)
  const [detail, setDetail] = useState<BookDetail>()
  const [query, setQuery] = useState('')
  const [format, setFormat] = useState<BookFormat | ''>('')
  const [maxBytes, setMaxBytes] = useState(20 * 1024 * 1024)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [file, setFile] = useState<File>()
  const [title, setTitle] = useState('')
  const [author, setAuthor] = useState('')
  const [edition, setEdition] = useState('')
  const [language, setLanguage] = useState('')
  const [fileKey, setFileKey] = useState(0)
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let active = true
    api<{ max_bytes: number }>('/books/settings').then(value => { if (active) setMaxBytes(value.max_bytes) }).catch(() => undefined)
    return () => { active = false }
  }, [])

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const params = new URLSearchParams()
    if (query) params.set('query', query)
    if (format) params.set('format', format)
    async function refresh() {
      try {
        const [rows, book] = await Promise.all([
          api<Book[]>(`/books?${params}`),
          selected ? api<BookDetail>(`/books/${selected}`) : Promise.resolve(undefined),
        ])
        if (active) { setBooks(rows); setDetail(book) }
      } catch (problem) { if (active) setError(message(problem)) }
      if (active) timer = setTimeout(refresh, 2500)
    }
    void refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [query, format, selected, revision])

  async function upload() {
    if (!file) return
    setError(''); setNotice('')
    if (file.size > maxBytes) { setError(bookErrors.book_size); return }
    const form = new FormData()
    form.append('file', file)
    for (const [key, value] of Object.entries({ title, author, edition, language })) form.append(key, value)
    setBusy(true)
    try {
      const response = await apiFetch('/api/books', { method: 'POST', body: form })
      const data = await response.json()
      if (!response.ok) throw new ApiError(data.error?.message ?? 'Не удалось загрузить книгу.', response.status, data.error?.code)
      setSelected(data.book.id)
      setNotice(data.duplicate ? 'Такая книга уже есть в библиотеке.' : 'Книга поставлена в очередь.')
      setFile(undefined); setFileKey(key => key + 1)
      setTitle(''); setAuthor(''); setEdition(''); setLanguage('')
      setRevision(value => value + 1)
    } catch (problem) { setError(message(problem)) }
    finally { setBusy(false) }
  }

  function changed(book?: BookDetail) {
    if (book) setDetail(book)
    else { setSelected(undefined); setDetail(undefined); setNotice('Книга удалена.') }
    setRevision(value => value + 1)
  }

  return <section className="library">
    <h2>Библиотека</h2>
    <RealReadingPrivacy />
    <ReadingPrivacy />
    <UnlinkedUsage />
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <div className="library-layout">
      <aside>
        <form className="library-form" onSubmit={event => { event.preventDefault(); void upload() }}>
          <h3>Загрузить книгу</h3>
          <label>Файл TXT, EPUB или PDF<input key={fileKey} type="file" accept=".txt,.epub,.pdf" required onChange={event => setFile(event.target.files?.[0])} /></label>
          <small>До {Math.floor(maxBytes / 1024 / 1024)} МиБ</small>
          <label>Название<input required maxLength={300} value={title} onChange={event => setTitle(event.target.value)} /></label>
          <label>Автор<input required maxLength={300} value={author} onChange={event => setAuthor(event.target.value)} /></label>
          <label>Издание<input maxLength={300} value={edition} onChange={event => setEdition(event.target.value)} /></label>
          <label>Язык<input maxLength={40} value={language} onChange={event => setLanguage(event.target.value)} /></label>
          <button disabled={busy || !file}>Загрузить</button>
        </form>
        <h3>Книги</h3>
        <div className="library-form">
          <label>Поиск по названию или автору<input value={query} maxLength={300} onChange={event => setQuery(event.target.value)} /></label>
          <label>Формат<select value={format} onChange={event => setFormat(event.target.value as BookFormat | '')}>
            <option value="">Все форматы</option>{(['txt', 'epub', 'pdf'] as const).map(value => <option key={value} value={value}>{value.toUpperCase()}</option>)}
          </select></label>
        </div>
        {books.length ? <ul className="library-list">{books.map(book => <li key={book.id}>
          <button aria-pressed={selected === book.id} onClick={() => { setSelected(book.id); setDetail(undefined); setError('') }}>
            <strong>{book.title}</strong><span>{book.author} · {book.format.toUpperCase()} · {statusLabels[book.status]}</span>
          </button>
        </li>)}</ul> : <p>Книг по выбранным условиям нет.</p>}
      </aside>
      {detail && detail.id === selected && <BookCard key={detail.id} book={detail} changed={changed} openPortrait={openPortrait}
        initialEssay={source?.book === detail.id ? source.essay : undefined}
        initialSection={source?.book === detail.id ? source.section : undefined} initialOffset={source?.offset} />}
    </div>
  </section>
}

function BookCard({ book, changed, initialEssay, initialSection, initialOffset, openPortrait }: {
  book: BookDetail; changed: (book?: BookDetail) => void; initialEssay?: string; initialSection?: string; initialOffset?: number
  openPortrait?: (id: string) => void
}) {
  const [editing, setEditing] = useState(false)
  const [fields, setFields] = useState({ title: book.title, author: book.author, edition: book.edition ?? '', language: book.language ?? '' })
  const [section, setSection] = useState<Section>()
  const [part, setPart] = useState<SectionText>()
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [connectionImpact, setConnectionImpact] = useState<{ id: string; topic: string; status: string }[]>([])
  const [busy, setBusy] = useState(false)
  const sourceRef = useRef<HTMLElement>(null)
  const readingRef = useRef<HTMLElement>(null)
  const pageHistory = useRef<number[]>([])
  const [openedEssay, setOpenedEssay] = useState<string>()

  useEffect(() => {
    if (part) sourceRef.current?.scrollIntoView?.({ block: 'start' })
  }, [part])

  async function action(run: () => Promise<void>) {
    setBusy(true); setError('')
    try { await run() } catch (problem) { setError(message(problem)) }
    finally { setBusy(false) }
  }
  function read(next: Section, offset = 0, direction: 'open' | 'next' | 'previous' = 'open') {
    void action(async () => {
      const result = await api<SectionText>(`/books/${book.id}/sections/${next.id}?offset=${offset}&page=true`)
      if (direction === 'open') pageHistory.current = []
      else if (direction === 'next' && part) pageHistory.current.push(part.offset)
      else if (direction === 'previous') pageHistory.current.pop()
      setSection(next); setPart(result)
    })
  }
  useEffect(() => {
    const target = book.sections.find(row => row.id === initialSection)
    if (target) read(target, initialOffset ?? 0)
    // The card is keyed by book and mounted when navigating to a source.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialSection, initialOffset])
  return <article className="library-card">
    <h3>{book.title}</h3>
    <p>{book.author} · {book.format.toUpperCase()} · {statusLabels[book.status]}</p>
    <p>{book.original_name} · {book.size_bytes} байт</p>
    <SourceMetadata metadata={book.source_metadata} />
    <OpenAIUsage bookId={book.id} />
    {book.error_code && <p role="alert">{bookErrors[book.error_code] ?? 'Не удалось обработать книгу.'}</p>}
    {error && <p role="alert">{error}</p>}
    {editing && <form className="library-form" onSubmit={event => {
      event.preventDefault()
      void action(async () => {
        changed(await api<BookDetail>(`/books/${book.id}`, { method: 'PATCH', body: { ...fields, version: book.version } }))
        setEditing(false)
      })
    }}>
      {(['title', 'author', 'edition', 'language'] as const).map((key, index) => <label key={key}>
        {['Название', 'Автор', 'Издание', 'Язык'][index]}<input required={index < 2} maxLength={key === 'language' ? 40 : 300}
          value={fields[key]} onChange={event => setFields({ ...fields, [key]: event.target.value })} />
      </label>)}
      <div className="library-actions">
        <button disabled={busy}>Сохранить</button><button type="button" onClick={() => setEditing(false)}>Отмена</button>
      </div>
    </form>}
    <div className="library-actions">
      {!editing && <button onClick={() => {
        setFields({ title: book.title, author: book.author, edition: book.edition ?? '', language: book.language ?? '' }); setEditing(true)
      }}>Редактировать метаданные</button>}
      <button disabled={busy || !['ready', 'failed'].includes(book.status)} onClick={() => void action(async () => {
        changed(await api<BookDetail>(`/books/${book.id}/reprocess`, { method: 'POST' })); setPart(undefined)
      })}>Повторить обработку</button>
      <button disabled={busy} onClick={() => void action(async () => {
        setConnectionImpact(await api(`/book-connections/books/${book.id}/impact`)); setConfirm(true)
      })}>Удалить книгу</button>
    </div>
    {confirm && <div><p>Удалить оригинал, извлечённый текст, анализ, связанные эссе, обсуждения и размышления?</p>
      {!!connectionImpact.length && <><p>Фрагменты этой книги будут удалены из сравнений. Их подтверждение будет снято.</p>
        <ul>{connectionImpact.map(c => <li key={c.id}>{c.topic}</li>)}</ul></>}
      <button disabled={busy} onClick={() => void action(async () => {
        await api<void>(`/books/${book.id}`, { method: 'DELETE' }); changed()
      })}>Подтвердить удаление</button> <button onClick={() => setConfirm(false)}>Отмена</button>
    </div>}
    {book.status === 'ready' && <>
      <FullReadingPanel bookId={book.id} openEssay={id => {
        setOpenedEssay(id); readingRef.current?.scrollIntoView?.({ block: 'start' })
      }} />
      <WorkPanel bookId={book.id} openSource={(id, offset) => {
        const target = book.sections.find(row => row.id === id)
        if (target) read(target, offset)
      }} />
      <section ref={readingRef}><ReadingPanel key={openedEssay ?? initialEssay ?? 'default'} bookId={book.id} initialEssay={openedEssay ?? initialEssay} openPortrait={openPortrait} openSource={(id, offset) => {
        const target = book.sections.find(row => row.id === id)
        if (target) read(target, offset)
      }} /></section>
      <h4>Структура</h4>
      <ol className="library-list">{book.sections.map(row => <li key={row.id}>
        <button aria-pressed={section?.id === row.id} onClick={() => read(row)}>
          {row.page_number ? `Страница ${row.page_number}` : row.heading || `Раздел ${row.position + 1}`}
        </button>
      </li>)}</ol>
      {part && section && <section ref={sourceRef} aria-label="Текст раздела">
        <h4>{section.page_number ? `Страница ${section.page_number}` : section.heading || `Раздел ${section.position + 1}`}</h4>
        <p>Позиция {part.offset} из {part.chars}</p>
        <pre className="library-text">{part.content}</pre>
        <div className="library-actions">
          <button disabled={busy || part.offset === 0} onClick={() => read(section,
            pageHistory.current.at(-1) ?? Math.max(0, part.offset - 12000), 'previous')}>Назад</button>
          <button disabled={busy || part.offset + Array.from(part.content).length >= part.chars}
            onClick={() => read(section, part.offset + Array.from(part.content).length, 'next')}>Далее</button>
        </div>
      </section>}
    </>}
  </article>
}
