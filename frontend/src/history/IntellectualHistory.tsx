import { useEffect, useState } from 'react'
import { api, errorText } from '../api'

type Kind = 'portrait' | 'reading' | 'question' | 'reflection' | 'conversation_question' | 'conversation_reflection'
type Event = { kind: Kind; id: string; at: string; version: number; title: string; status: string | null
  book_id: string | null; essay_id: string | null; session_id?: string | null; action?: string }
type Page = { events: Event[]; total: number; complete: boolean }
type Detail = { kind: Kind; id: string; value: { current?: { content: string; valid_from?: string | null
  valid_until?: string | null; sources: { text?: string | null; message_id?: string | null }[] } | null
  content?: string; status?: string; book_id?: string; essay_id?: string; source_essay_id?: string | null; session_id?: string } }
const labels: Record<Kind, string> = { portrait: 'Портрет', reading: 'Прочтение', question: 'Вопрос', reflection: 'Размышление',
  conversation_question: 'Вопрос беседы', conversation_reflection: 'Размышление беседы' }
const statuses: Record<string, string> = { open: 'Открыто', closed: 'Закрыто', ready: 'Готово' }
const date = (value: string) => new Date(value).toLocaleString('ru-RU')

export function IntellectualHistory({ openPortrait, openBook, openReflection, openInterview }: {
  openPortrait: (id: string) => void; openBook: (book: string, essay: string) => void; openReflection: (id: string) => void
  openInterview?: (session: string, reflection: string) => void
}) {
  const [kind, setKind] = useState<Kind | ''>('')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<Page>()
  const [selected, setSelected] = useState<Event>()
  const [detail, setDetail] = useState<Detail>()
  const [error, setError] = useState('')
  const [detailError, setDetailError] = useState('')
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    const focus = () => setRefresh(n => n + 1)
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [])
  useEffect(() => {
    let active = true
    setPage(undefined); setError(''); setSelected(undefined); setDetail(undefined)
    const params = new URLSearchParams({ offset: String(offset), limit: '30' })
    if (kind) params.set('kind', kind)
    if (start) params.set('start', new Date(start + 'T00:00:00').toISOString())
    if (end) params.set('end', new Date(end + 'T23:59:59.999').toISOString())
    api<Page>('/intellectual-history?' + params).then(data => { if (active) setPage(data) })
      .catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [kind, start, end, offset, refresh])
  useEffect(() => {
    let active = true
    setDetail(undefined); setDetailError('')
    if (selected) api<Detail>(`/intellectual-history/${selected.kind}/${selected.id}?version=${selected.version}`)
      .then(data => { if (active) setDetail(data) }).catch(e => { if (active) setDetailError(errorText(e)) })
    return () => { active = false }
  }, [selected])
  return <section className="panel" aria-label="Интеллектуальная история">
    <h2>Интеллектуальная история</h2>
    <p>События отражают сохранённые записи. Для вопросов и размышлений показано последнее изменение. Дата записи портрета отличается от периода актуальности позиции.</p>
    <div className="library-form">
      <label>Тип события<select value={kind} onChange={e => { setKind(e.target.value as Kind | ''); setOffset(0) }}>
        <option value="">Все типы</option>{Object.entries(labels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </select></label>
      <DateField label="С даты" value={start} onChange={value => { setStart(value); setOffset(0) }} />
      <DateField label="По дату" value={end} onChange={value => { setEnd(value); setOffset(0) }} />
      <button type="button" onClick={() => setRefresh(n => n+1)}>Обновить историю</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {!page && !error && <p role="status">Загрузка истории…</p>}
    {page && <>{!page.complete && <p role="status">История портрета неполна. Удалённые сведения не восстанавливаются.</p>}
      {!page.events.length && <p>Событий по выбранным условиям нет.</p>}
      <ol>{page.events.map(row => <li key={row.kind + row.id + row.version}>
        <button type="button" onClick={() => setSelected(row)}>{date(row.at)} · {labels[row.kind]} · {row.title}
          {row.status && ` · ${statuses[row.status] ?? row.status}`}{row.kind === 'portrait' && ` · v${row.version}`}</button>
      </li>)}</ol>
      <button disabled={!offset} onClick={() => setOffset(n => Math.max(0, n-30))}>Новее</button>{' '}
      <button disabled={offset+30 >= page.total} onClick={() => setOffset(n => n+30)}>Раньше</button>
    </>}
    {selected && <article><h3>{labels[selected.kind]} · {date(selected.at)}</h3>
      {detailError && <p role="alert">{detailError} <button onClick={() => setRefresh(n => n+1)}>Обновить</button></p>}
      {!detail && !detailError && <p role="status">Загрузка записи…</p>}
      {detail && <>{detail.kind === 'portrait' && detail.value.current && <>
        <p>Версия {selected.version} · {detail.value.current.content}</p>
        <p>Период актуальности: {detail.value.current.valid_from ?? 'не указано'} — {detail.value.current.valid_until ?? 'не указано'}</p>
        {detail.value.current.sources.map((s, i) => <p key={i}>Основание · {s.text ?? (s.message_id ? 'Реплика интервью' : 'Недоступно')}</p>)}
        <button onClick={() => openPortrait(selected.id)}>Открыть элемент портрета</button>
      </>}
      {detail.kind === 'reading' && selected.book_id && <>
        <button onClick={() => openBook(selected.book_id!, selected.id)}>Открыть эссе</button>
        {detail.value.source_essay_id && <button onClick={() => openBook(selected.book_id!, detail.value.source_essay_id!)}>
          Открыть связанное исходное эссе</button>}
      </>}
      {(detail.kind === 'question' || detail.kind === 'reflection') && <><p>{detail.value.content}</p>
        <button onClick={() => openReflection(selected.id)}>Открыть сохранённую запись</button>
        {selected.book_id && selected.essay_id && <button onClick={() => openBook(selected.book_id!, selected.essay_id!)}>Открыть исходное эссе</button>}</>}
      {(detail.kind === 'conversation_question' || detail.kind === 'conversation_reflection') && <>
        <p>{detail.value.content}</p>
        {openInterview && detail.value.session_id && <button onClick={() => openInterview(detail.value.session_id!, selected.id)}>
          Открыть исходную беседу</button>}
      </>}
      </>}
    </article>}
  </section>
}
import { DateField } from '../components/DateField'
