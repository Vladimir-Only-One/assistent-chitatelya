import { useEffect, useState } from 'react'
import { api, errorText } from '../api'
import type { Choice, ExternalSettings, Material, Preview, Question, Search } from './types'
import './external.css'

const labels: Record<string, string> = {
  pending: 'Ожидает согласия', cancelled: 'Отменён', running: 'Выполняется',
  succeeded: 'Завершён', failed: 'Ошибка', limited: 'Превышен лимит', expired: 'Срок истёк',
}
const date = (value: string) => new Date(value).toLocaleString('ru-RU')

export function ExternalSources() {
  const [settings, setSettings] = useState<ExternalSettings>()
  const [books, setBooks] = useState<Choice[]>([])
  const [questions, setQuestions] = useState<Question[]>([])
  const [query, setQuery] = useState('')
  const [book, setBook] = useState('')
  const [question, setQuestion] = useState('')
  const [preview, setPreview] = useState<Preview>()
  const [result, setResult] = useState<Search>()
  const [history, setHistory] = useState<Search[]>([])
  const [saved, setSaved] = useState<Material[]>([])
  const [filter, setFilter] = useState('')
  const [revision, setRevision] = useState(0)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    let active = true
    setLoading(true)
    Promise.all([api<ExternalSettings>('/external/settings'), api<Choice[]>('/books'),
      api<Question[]>('/knowledge/nodes?kind=question'), api<Search[]>('/external/searches'),
      api<Material[]>('/external/materials?query=' + encodeURIComponent(filter))])
      .then(([s, b, q, h, m]) => {
        if (active) { setSettings(s); setBooks(b); setQuestions(q); setHistory(h); setSaved(m) }
      }).catch(e => { if (active) setError(errorText(e)) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [revision, filter])

  async function run(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  function refresh() { setRevision(v => v + 1) }
  function prepare() {
    void run(async () => {
      const p = await api<Preview>('/external/searches/preview', { method: 'POST',
        body: { query, book_id: book || null, question_id: question || null } })
      setPreview(p); setResult(undefined)
    })
  }
  function cancel() {
    if (!preview) return
    void run(async () => {
      await api('/external/searches/' + preview.id + '/cancel', { method: 'POST' })
      setPreview(undefined); setNotice('Отправка отменена. Поиск не выполнялся.'); refresh()
    })
  }
  function execute() {
    if (!preview) return
    void run(async () => {
      try {
        const r = await api<Search>('/external/searches/' + preview.id + '/execute',
          { method: 'POST', body: { consent: true } })
        setResult(r)
      } finally { setPreview(undefined); refresh() }
    })
  }
  function updated(m: Material) {
    setResult(r => r?.materials ? { ...r, materials: r.materials.map(x => x.id === m.id ? m : x) } : r)
    setSaved(rows => rows.map(x => x.id === m.id ? m : x))
    refresh()
  }
  function removed(id: string) {
    setResult(r => r?.materials ? { ...r, materials: r.materials.filter(x => x.id !== id) } : r)
    setSaved(rows => rows.filter(x => x.id !== id))
    refresh()
  }
  const card = (m: Material) => <MaterialCard key={m.id + ':' + m.version} material={m} books={books}
    questions={questions} busy={busy} onUpdate={updated} onRemove={removed} run={run} />

  return <section className="external">
    <h2>Внешние источники</h2>
    <p>Дополнительные материалы хранятся отдельно от текста книги. Поиск требует согласия на каждый запрос.</p>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {loading && <p role="status">Загрузка…</p>}
    {settings && <p>Провайдер {settings.provider === 'fixture' ? 'локальный тестовый' : 'отключён'} ·
      {' '}Запросы сегодня {settings.used_requests}/{settings.request_limit} · Расход {settings.used_cost}/{settings.budget}</p>}
    {preview ? <section className="external-panel" aria-label="Согласие на поиск">
      <h3>Проверьте запрос перед отправкой</h3>
      <p>Запрос <strong>{preview.query}</strong></p>
      <p>Провайдер {preview.provider} · Передаётся только запрос. Текст книги, портрет и беседы не передаются.</p>
      <p>Оценка стоимости {preview.estimated_cost} · Дневной бюджет {preview.budget} ·
        {' '}Запросы {preview.used_requests}/{preview.request_limit}</p>
      <button disabled={busy} onClick={execute}>Согласиться и искать</button>{' '}
      <button disabled={busy} onClick={cancel}>Отменить или изменить запрос</button>
    </section> : <form className="external-panel" onSubmit={e => { e.preventDefault(); prepare() }}>
      <label>Поисковый запрос<input required maxLength={500} value={query} onChange={e => setQuery(e.target.value)} /></label>
      <label>Книга (необязательно)<select value={book} onChange={e => setBook(e.target.value)}>
        <option value="">Без книги</option>{books.map(b => <option key={b.id} value={b.id}>{b.title}</option>)}
      </select></label>
      <label>Вопрос (необязательно)<select value={question} onChange={e => setQuestion(e.target.value)}>
        <option value="">Без вопроса</option>{questions.map(q => <option key={q.id} value={q.id}>{q.name}</option>)}
      </select></label>
      <button disabled={busy || !settings?.enabled || !query.trim()}>Подготовить поиск</button>
    </form>}
    {result && <section><h3>Результаты · {result.query}</h3>
      {result.status !== 'succeeded' && <p>{labels[result.status] ?? result.status}</p>}
      {result.status === 'succeeded' && !result.materials?.length && <p>Ничего не найдено.</p>}
      {result.materials?.map(card)}
    </section>}
    <section><h3>История поисков</h3>
      {!history.length && <p>История пуста.</p>}
      <div className="search-history-list">
      {history.map(h => <button key={h.id} type="button" disabled={busy || !!preview} onClick={() => void run(async () => {
        setResult(await api<Search>('/external/searches/' + h.id))
      })}>{h.query} · {labels[h.status] ?? h.status}</button>)}
      </div>
    </section>
    <section><h3>Сохранённые материалы</h3>
      <label>Поиск по сохранённым<input maxLength={200} value={filter} onChange={e => setFilter(e.target.value)} /></label>
      {!saved.length && !loading && <p>Сохранённых материалов нет.</p>}
      {saved.map(card)}
    </section>
  </section>
}

function MaterialCard({ material: m, books, questions, busy, onUpdate, onRemove, run }: {
  material: Material; books: Choice[]; questions: Question[]; busy: boolean
  onUpdate: (m: Material) => void; onRemove: (id: string) => void
  run: (action: () => Promise<void>) => Promise<void>
}) {
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [note, setNote] = useState(m.note)
  const [reviewed, setReviewed] = useState(m.verification === 'user_reviewed')
  const [book, setBook] = useState(m.book_id ?? '')
  const [question, setQuestion] = useState(m.question_id ?? '')
  function save(state: 'saved' | 'rejected') {
    void run(async () => {
      const updated = await api<Material>('/external/materials/' + m.id, { method: 'PATCH',
        body: { version: m.version, state, note, reviewed, book_id: book || null, question_id: question || null } })
      onUpdate(updated); setEditing(false)
    })
  }
  return <article className="external-panel">
    <small>Внешний материал · {m.fixture ? 'Вымышленный тестовый источник' : 'Источник'} ·
      {' '}{m.verification === 'user_reviewed' ? 'Просмотрен пользователем' : 'Не проверен'} ·
      {' '}{m.state === 'saved' ? 'Сохранён' : m.state === 'rejected' ? 'Отклонён' : 'Новый'}</small>
    <h4>{m.title}</h4>
    <button onClick={() => setOpen(v => !v)}>{open ? 'Скрыть источник' : 'Открыть источник'}</button>
    {open && <div>
      <p>Автор {m.author ?? 'не указан'} · Получен {date(m.received_at)}</p>
      <p>Адрес {m.url}</p>
      <blockquote>{m.excerpt || 'Фрагмент отсутствует.'}</blockquote>
      <p>Ограничения {m.limitations || 'не указаны'}</p>
      <p>Запрос {m.query ?? m.search_id}{m.provider && ' · ' + m.provider}</p>
    </div>}
    {m.note && <p>Пояснение {m.note}</p>}
    {m.book_id && <p>Книга {books.find(b => b.id === m.book_id)?.title ?? 'Недоступна'}</p>}
    {m.question_id && <p>Вопрос {questions.find(q => q.id === m.question_id)?.name ?? 'Недоступен'}</p>}
    {editing ? <form onSubmit={e => { e.preventDefault(); save('saved') }}>
      <label>Пояснение<textarea required maxLength={2000} value={note} onChange={e => setNote(e.target.value)} /></label>
      <label>Книга<select value={book} onChange={e => setBook(e.target.value)}>
        <option value="">Без книги</option>{books.map(b => <option key={b.id} value={b.id}>{b.title}</option>)}
      </select></label>
      <label>Вопрос<select value={question} onChange={e => setQuestion(e.target.value)}>
        <option value="">Без вопроса</option>{questions.map(q => <option key={q.id} value={q.id}>{q.name}</option>)}
      </select></label>
      <label><input type="checkbox" required checked={reviewed} onChange={e => setReviewed(e.target.checked)} />
        {' '}Я просмотрел источник и его ограничения</label>
      <button disabled={busy || !reviewed || !note.trim()}>Сохранить</button>{' '}
      <button type="button" onClick={() => setEditing(false)}>Отмена</button>
    </form> : <>
      <button disabled={busy} onClick={() => { setOpen(true); setEditing(true) }}>
        {m.state === 'saved' ? 'Редактировать' : 'Подготовить сохранение'}</button>{' '}
      {m.state !== 'rejected' && <button disabled={busy} onClick={() => save('rejected')}>Отклонить</button>}{' '}
      {m.state === 'saved' && <button disabled={busy} onClick={() => setConfirm(true)}>Удалить</button>}
    </>}
    {confirm && <p role="alert">Удалить только этот материал?{' '}
      <button disabled={busy} onClick={() => void run(async () => {
        await api('/external/materials/' + m.id + '?version=' + m.version + '&confirmed=true', { method: 'DELETE' })
        onRemove(m.id); setConfirm(false)
      })}>Подтвердить удаление</button>{' '}
      <button onClick={() => setConfirm(false)}>Отмена</button></p>}
  </article>
}
