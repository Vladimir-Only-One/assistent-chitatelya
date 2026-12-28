import { useEffect, useState } from 'react'
import { api, errorText } from './api'
import { statusLabels, type Book } from './library/types'

export function CabinetOverview({ openBook, openLibrary, openPortrait, openHistory }: {
  openBook: (id: string) => void
  openLibrary: () => void
  openPortrait: () => void
  openHistory: () => void
}) {
  const [books, setBooks] = useState<Book[]>()
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let active = true
    api<Book[]>('/books').then(rows => {
      if (active) { setBooks(rows); setError('') }
    }).catch(problem => { if (active) setError(errorText(problem)) })
    return () => { active = false }
  }, [revision])

  return <section className="cabinet-overview" aria-label="Обзор кабинета">
    <div className="overview-heading">
      <div><p className="brand-kicker">Личная библиотека</p><h2>На вашей полке</h2></div>
      <button onClick={openLibrary}>Открыть библиотеку</button>
    </div>
    {error && <div className="notice error" role="alert">{error} <button onClick={() => setRevision(n => n + 1)}>Повторить</button></div>}
    {!books && !error && <p className="muted">Загружаем библиотеку…</p>}
    {books?.length === 0 && <div className="overview-empty">
      <p>На полке пока нет книг. Загрузите книгу в библиотеку, чтобы начать чтение.</p>
      <button className="button primary" onClick={openLibrary}>Перейти в библиотеку</button>
    </div>}
    {!!books?.length && <div className="overview-books">
      {books.slice(0, 6).map((book, index) => <article className="overview-book" key={book.id}>
        <div className={'book-cover cover-' + index % 4} aria-hidden="true">
          <span className="cover-ornament">✦</span><span className="cover-title">{book.title}</span>
          <span className="cover-rule" /><span className="cover-author">{book.author}</span>
        </div>
        <h3>{book.title}</h3><p className="muted">{book.author}</p>
        <small>{statusLabels[book.status]}</small>
        <button onClick={() => openBook(book.id)}>Открыть книгу</button>
      </article>)}
    </div>}
    <div className="overview-links">
      <article><p className="brand-kicker">Личное</p><h3>Мой портрет</h3>
        <p>Интересы и высказывания, которые помогают персонализировать чтение.</p>
        <button onClick={openPortrait}>Открыть портрет</button></article>
      <article><p className="brand-kicker">Архив</p><h3>Интеллектуальная история</h3>
        <p>Вернитесь к предыдущим прочтениям и размышлениям.</p>
        <button onClick={openHistory}>Открыть историю</button></article>
    </div>
  </section>
}
