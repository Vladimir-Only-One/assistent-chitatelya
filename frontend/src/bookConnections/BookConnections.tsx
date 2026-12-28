import { useEffect, useState } from 'react'
import { api, errorText } from '../api'
import { fragmentKey, locationLabel, statusLabel, type BookChoice, type Connection, type ConnectionList,
  type FragmentKey, type FragmentOption, type Values } from './types'
import './connections.css'

export function BookConnections({ openSource, initial }: { openSource: (book: string, section: string, offset: number) => void;
  initial?: string }) {
  const [rows, setRows] = useState<ConnectionList[]>([])
  const [books, setBooks] = useState<BookChoice[]>([])
  const [selected, setSelected] = useState<string | undefined>(initial)
  const [detail, setDetail] = useState<Connection>()
  const [query, setQuery] = useState('')
  const [editing, setEditing] = useState(false)
  const [creating, setCreating] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [reviewed, setReviewed] = useState(false)
  const [deletion, setDeletion] = useState<{ version: number; book_count: number; fragment_count: number }>()
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let active = true
    const timer = setTimeout(() => {
      setLoading(true)
      Promise.all([api<ConnectionList[]>(`/book-connections?query=${encodeURIComponent(query)}`),
        api<BookChoice[]>('/book-connections/books')]).then(([list, choices]) => {
        if (active) { setRows(list); setBooks(choices) }
      }).catch(e => { if (active) setError(errorText(e)) }).finally(() => { if (active) setLoading(false) })
    }, 180)
    return () => { active = false; clearTimeout(timer) }
  }, [query, revision])
  useEffect(() => {
    let active = true
    if (!selected) return
    api<Connection>(`/book-connections/${selected}`).then(value => { if (active) setDetail(value) })
      .catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [selected, revision])
  function choose(id?: string) {
    setSelected(id); setDetail(undefined); setCreating(false); setEditing(false)
    setReviewed(false); setDeletion(undefined); setError('')
  }
  function updated(value: Connection) {
    setDetail(value); setSelected(value.id); setCreating(false); setEditing(false)
    setReviewed(false); setDeletion(undefined); setRevision(v => v + 1)
  }
  async function run(action: () => Promise<void>) {
    setBusy(true); setError('')
    try { await action() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  return <section className="connections">
    <h2>Связи книг</h2>
    <p>Сопоставляйте фрагменты книг и отдельно записывайте собственную интерпретацию.</p>
    {error && <p role="alert">{error} <button onClick={() => { setError(''); setRevision(v => v + 1) }}>Обновить</button></p>}
    <div className="connections-layout">
      <aside>
        <label>Поиск сравнений<input value={query} maxLength={200} onChange={e => setQuery(e.target.value)} /></label>
        <button onClick={() => { choose(); setCreating(true) }}>Создать сравнение</button>
        {loading ? <p role="status">Загрузка сравнений…</p> : !rows.length ? <p>Сравнений нет.</p> :
          <ul>{rows.map(row => <li key={row.id}><button aria-pressed={selected === row.id} onClick={() => choose(row.id)}>
            {row.topic} · {statusLabel[row.status]}<small>{row.book_titles.map(t => t ?? 'Книга удалена').join(' · ')}</small>
          </button></li>)}</ul>}
      </aside>
      <article className="connections-card">
        {(creating || editing) && <ConnectionForm key={creating ? 'new' : detail?.id} books={books}
          initial={editing ? detail : undefined} busy={busy} cancel={() => { setCreating(false); setEditing(false) }}
          save={values => void run(async () => {
            const path = `/book-connections${editing && detail ? `/${detail.id}` : ''}`
            updated(await api<Connection>(path, { method: editing ? 'PATCH' : 'POST',
              body: { ...values, ...(editing && detail ? { version: detail.version } : {}) } }))
          })} />}
        {!creating && !editing && detail && <>
          <h3>{detail.topic}</h3>
          <p>{statusLabel[detail.status]} · версия {detail.version}</p>
          {detail.sources_changed && <p role="alert">Книга или фрагмент изменились либо стали недоступны. Подтверждение снято. Проверьте оставшиеся источники перед подтверждением.</p>}
          <h4>Книги</h4>
          <ul>{detail.books.map(b => <li key={b.id}>{b.title ?? 'Книга удалена'}{!b.available && ' · недоступна'}</li>)}</ul>
          {(detail.available_source_books < 2 || detail.missing_sources.length > 0) &&
            <p role="status">Недостаточно фрагментов для полного сопоставления. Для подтверждения нужны доступные фрагменты минимум двух книг.</p>}
          <h4>Фрагменты исходного текста</h4>
          {!detail.fragments.length && <p>Фрагменты не выбраны.</p>}
          {detail.fragments.map(f => <section key={f.id}>
            <strong>{f.book_title} · {locationLabel(f)}</strong>
            {f.available ? <><blockquote>{f.text}</blockquote><button onClick={() => openSource(f.book_id, f.section_id, f.offset_char)}>
              Открыть источник</button></> : <p>Фрагмент недоступен.</p>}
          </section>)}
          <h4>Сходства</h4><p>{detail.similarities || 'Не указаны.'}</p>
          <h4>Различия</h4><p>{detail.differences || 'Не указаны.'}</p>
          <h4>Интерпретация пользователя</h4><p>{detail.interpretation || 'Не указана.'}</p>
          <h4>Ограничения</h4><p>{detail.limitations || 'Не указаны.'}</p>
          <div className="connections-actions">
            <button onClick={() => { setEditing(true); setDeletion(undefined) }}>Редактировать</button>
            <label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)} /> Я проверил источники</label>
            <button disabled={busy || !reviewed || detail.status === 'confirmed'} onClick={() => void run(async () => {
              updated(await api<Connection>(`/book-connections/${detail.id}/confirm`, { method: 'POST',
                body: { version: detail.version, reviewed } }))
            })}>Подтвердить</button>
            <button disabled={busy} onClick={() => void run(async () => {
              setDeletion(await api(`/book-connections/${detail.id}/deletion`))
            })}>Удалить</button>
          </div>
          {deletion && <div role="alert"><p>Удалить сравнение, привязки к {deletion.book_count} книгам и {deletion.fragment_count} фрагментам? Книги сохранятся.</p>
            <button disabled={busy} onClick={() => void run(async () => {
              await api<void>(`/book-connections/${detail.id}?version=${deletion.version}&confirmed=true`, { method: 'DELETE' })
              choose(); setRevision(v => v + 1)
            })}>Подтвердить удаление</button> <button onClick={() => setDeletion(undefined)}>Отмена</button>
          </div>}
        </>}
        {!creating && !editing && !detail && <p>Выберите сравнение или создайте новое.</p>}
      </article>
    </div>
  </section>
}

function ConnectionForm({ books, initial, busy, save, cancel }: {
  books: BookChoice[]; initial?: Connection; busy: boolean; save: (values: Values) => void; cancel: () => void
}) {
  const [topic, setTopic] = useState(initial?.topic ?? '')
  const [similarities, setSimilarities] = useState(initial?.similarities ?? '')
  const [differences, setDifferences] = useState(initial?.differences ?? '')
  const [interpretation, setInterpretation] = useState(initial?.interpretation ?? '')
  const [limitations, setLimitations] = useState(initial?.limitations ?? '')
  const [ids, setIds] = useState<string[]>(initial?.books.filter(b => b.available && b.book_id).map(b => b.book_id!) ?? [])
  const [fragments, setFragments] = useState<FragmentKey[]>(initial?.fragments.filter(f => f.available)
    .map(({ book_id, section_id, offset_char }) => ({ book_id, section_id, offset_char })) ?? [])
  const [notice, setNotice] = useState('')
  function toggleBook(id: string) {
    if (ids.includes(id)) {
      setIds(ids.filter(v => v !== id)); setFragments(fragments.filter(f => f.book_id !== id))
    } else setIds([...ids, id])
  }
  function toggleFragment(f: FragmentKey) {
    const key = fragmentKey(f)
    setFragments(current => current.some(v => fragmentKey(v) === key)
      ? current.filter(v => fragmentKey(v) !== key) : [...current, f])
  }
  return <form className="connections-form" onSubmit={e => {
    e.preventDefault()
    if (ids.length < 2) { setNotice('Выберите минимум две разные книги.'); return }
    save({ topic, similarities, differences, interpretation, limitations, book_ids: ids, fragments })
  }}>
    <h3>{initial ? 'Редактирование сравнения' : 'Новое сравнение'}</h3>
    <label>Тема или вопрос<input required maxLength={300} value={topic} onChange={e => setTopic(e.target.value)} /></label>
    <fieldset><legend>Книги</legend>
      {!books.length && <p>Нет готовых книг. Загрузите две книги в библиотеку.</p>}
      {books.map(b => <label key={b.id}><input type="checkbox" checked={ids.includes(b.id)} onChange={() => toggleBook(b.id)} />
        {b.title} · {b.author}</label>)}
    </fieldset>
    {initial?.books.some(b => !b.available) && <p>Недоступные книги и их фрагменты будут удалены из сравнения при сохранении.</p>}
    {ids.map(id => {
      const book = books.find(b => b.id === id)
      return book && <FragmentPicker key={id} book={book} selected={fragments} toggle={toggleFragment} />
    })}
    {(['similarities', 'differences', 'interpretation', 'limitations'] as const).map((field, index) => {
      const values = [similarities, differences, interpretation, limitations]
      const setters = [setSimilarities, setDifferences, setInterpretation, setLimitations]
      return <label key={field}>{['Сходства', 'Различия', 'Интерпретация пользователя', 'Ограничения и недостаток данных'][index]}
        <textarea maxLength={[4000, 4000, 6000, 2000][index]} value={values[index]} onChange={e => setters[index](e.target.value)} />
      </label>
    })}
    {notice && <p role="alert">{notice}</p>}
    <div className="connections-actions">
      <button disabled={busy}>Сохранить черновик</button> <button type="button" onClick={cancel}>Отмена</button>
    </div>
  </form>
}

function FragmentPicker({ book, selected, toggle }: { book: BookChoice; selected: FragmentKey[]; toggle: (f: FragmentKey) => void }) {
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [items, setItems] = useState<FragmentOption[]>([])
  const [next, setNext] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    let active = true
    const timer = setTimeout(() => {
      setLoading(true); setError('')
      api<{ items: FragmentOption[]; next_offset: number | null }>(
        `/book-connections/books/${book.id}/fragments?query=${encodeURIComponent(query)}&offset=${offset}`)
        .then(value => { if (active) { setItems(value.items); setNext(value.next_offset) } })
        .catch(e => { if (active) setError(errorText(e)) }).finally(() => { if (active) setLoading(false) })
    }, 180)
    return () => { active = false; clearTimeout(timer) }
  }, [book.id, query, offset])
  return <fieldset><legend>Фрагменты · {book.title}</legend>
    {book.model && <details><summary>Модель произведения</summary><p>{book.model.summary}</p>
      <p>Темы · {book.model.themes.join(', ')}</p>
      <ul>{book.model.claims.map((c, i) => <li key={i}>{c.kind} · {c.text}</li>)}</ul></details>}
    {!!book.knowledge?.length && <details><summary>Подтверждённые записи карты знаний</summary>
      <ul>{book.knowledge.map((n, i) => <li key={i}>{n.kind === 'concept' ? 'Понятие' : 'Вопрос'} · {n.name} · {n.description}</li>)}</ul>
    </details>}
    <label>Поиск в книге<input value={query} maxLength={200} onChange={e => { setQuery(e.target.value); setOffset(0) }} /></label>
    {error && <p role="alert">{error}</p>}
    {loading ? <p>Загрузка фрагментов…</p> : !items.length ? <p>Доступных фрагментов нет.</p> :
      <ul>{items.map(f => {
        const key = { book_id: book.id, section_id: f.section_id, offset_char: f.offset_char }
        return <li key={fragmentKey(key)}><label><input type="checkbox"
          checked={selected.some(v => fragmentKey(v) === fragmentKey(key))} onChange={() => toggle(key)} />
          {locationLabel(f)}</label><blockquote>{f.text}</blockquote></li>
      })}</ul>}
    <button type="button" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 30))}>Назад</button>
    <button type="button" disabled={next === null} onClick={() => setOffset(next ?? 0)}>Далее</button>
    <p>Выбрано фрагментов · {selected.filter(f => f.book_id === book.id).length}</p>
  </fieldset>
}
