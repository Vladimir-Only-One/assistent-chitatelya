import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { DateField } from '../components/DateField'
import { api, errorText } from '../api'
import { SelectionActions } from '../discussion/Discussion'
import { ReadingComparison } from './ReadingComparison'
import { FullDiscussion } from './FullDiscussion'

function isFullReading(generator: string) {
  return /^full-reading-\d+$/.test(generator)
}

type Mode = 'neutral' | 'moderate' | 'deep'
type Pages = '1-2' | '3-4' | '5-6'
type Context = { id: string; version: number; kind: string; origin: string; confirmation: string; content: string
  conditions?: string | null; valid_from?: string | null; valid_until?: string | null
  sources?: { id: string; kind: string; text: string | null; excerpt?: string | null; message_id: string | null }[] }
type Run = { id: string; version: number; status: string }
type Note = { paragraph: number; kind: string; text: string; chunk_id: string | null; quote: string | null
  translation: string | null; context_id: string | null; context_version: number | null; provenance: string }
type Result = { paragraphs: { text: string; sources: string[] }[]; notes: Note[]; limitations: string[]
  words: number; short_source: boolean; range: number[] }
type Essay = { id: string; run_id: string; status: 'queued' | 'running' | 'failed' | 'ready'
  phase: 'context' | 'generate' | 'verify' | 'complete'; error_code: string | null; created_at: string
  generation_attempts: number
  settings: { goal: string; mode: Mode; pages: Pages; run_version: number; generator: string
    model?: string; style?: string; book_version?: number; execution?: string; plan_digest?: string }
  historical_at?: string | null; history_complete?: boolean | null; source_essay_id?: string | null
  context: Context[]; result?: Result | null }
type Preview = { suggested_mode: Mode; reason: string; items: Context[]; history_token?: string
  history_complete?: boolean; history_at?: string; run_version?: number }
type HistoryEvents = { events: { at: string; action: string }[]; total: number; complete: boolean }
const eventLabels: Record<string, string> = { created: 'Добавление', edited: 'Изменение', reviewed: 'Решение по гипотезе',
  link_added: 'Добавление связи', link_removed: 'Удаление связи', related_deleted: 'Удаление связанного элемента',
  interview_source_removed: 'Удаление источника' }
type Chunk = { section_id: string; start_char: number; content: string }

const modes: Record<Mode, string> = { neutral: 'Нейтральный', moderate: 'Умеренный', deep: 'Глубокий' }
const phases = { context: 'Подготовка контекста', generate: 'Генерация', verify: 'Проверка', complete: 'Готово' }
const labels: Record<string, string> = { meaning: 'Смысл', interpretation: 'Интерпретация', personal: 'Личная значимость',
  alternative: 'Альтернативный взгляд', external: 'Внешний контекст', question: 'Вопрос' }
const origins: Record<string, string> = { direct_statement: 'Прямое высказывание', observation: 'Наблюдение',
  hypothesis: 'Гипотеза', unconfirmed: 'Не подтверждено', confirmed: 'Подтверждено', rejected: 'Отклонено' }

export function ReadingPanel({ bookId, openSource, initialEssay, openPortrait }: { bookId: string; openSource: (section: string, offset: number) => void; initialEssay?: string; openPortrait?: (id: string) => void }) {
  const [runs, setRuns] = useState<Run[]>([])
  const [runId, setRunId] = useState('')
  const [goal, setGoal] = useState('')
  const [mode, setMode] = useState<Mode>('neutral')
  const [pages, setPages] = useState<Pages>('1-2')
  const [preview, setPreview] = useState<Preview>()
  const [selected, setSelected] = useState<string[]>([])
  const [essays, setEssays] = useState<Essay[]>([])
  const [essay, setEssay] = useState<Essay>()
  const [essayId, setEssayId] = useState(initialEssay ?? '')
  const [hidden, setHidden] = useState<string[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [historical, setHistorical] = useState(false)
  const [historyAt, setHistoryAt] = useState('')
  const [dateInput, setDateInput] = useState('')
  const [events, setEvents] = useState<HistoryEvents>()
  const [eventOffset, setEventOffset] = useState(0)
  const [eventRetry, setEventRetry] = useState(0)
  const [eventError, setEventError] = useState('')
  const [sourceEssay, setSourceEssay] = useState('')
  const [historyConfirmed, setHistoryConfirmed] = useState(false)
  const requestKey = useRef(crypto.randomUUID())
  const revision = useRef(0)
  const base = `/books/${bookId}/readings`

  useEffect(() => {
    if (!historical) return
    let active = true
    setEvents(undefined); setEventError('')
    api<HistoryEvents>(`/portrait/retrospective/events?offset=${eventOffset}&limit=50`)
      .then(data => { if (active) setEvents(data) }).catch(e => { if (active) setEventError(errorText(e)) })
    return () => { active = false }
  }, [historical, eventOffset, eventRetry])

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      const current = revision.current
      try {
        const [models, history, detail] = await Promise.all([
          api<Run[]>(`/books/${bookId}/work`), api<Essay[]>(base),
          essayId ? api<Essay>(`${base}/${essayId}`) : Promise.resolve(undefined),
        ])
        if (active && current === revision.current) {
          setRuns(models.filter(item => item.status === 'ready'))
          setRunId(old => old || models.find(item => item.status === 'ready')?.id || '')
          setEssays(history); setEssay(detail)
        }
      } catch (problem) { if (active) setError(errorText(problem)) }
      if (active) timer = setTimeout(refresh, 3000)
    }
    void refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [base, bookId, essayId])

  function changed() { requestKey.current = crypto.randomUUID(); revision.current++; setHistoryConfirmed(false) }
  function invalidate() { changed(); setPreview(undefined); setSelected([]); setHistoryConfirmed(false) }
  async function action(fn: () => Promise<void>) {
    setBusy(true); setError('')
    try { await fn() } catch (problem) { setError(errorText(problem)) }
    finally { setBusy(false) }
  }
  async function loadPreview() {
    const current = revision.current
    let at = historyAt
    if (historical && !at) {
      const parsed = new Date(dateInput)
      if (!dateInput || Number.isNaN(parsed.getTime()) || parsed.getTime() > Date.now()) {
        setError('Выберите дату и время прошлого состояния.'); return
      }
      at = parsed.toISOString()
    }
    const data = await api<Preview>(`${base}/preview`, { method: 'POST', body: { run_id: runId, goal,
      ...(historical ? { context_mode: 'historical', history_at: at } : {}) } })
    if (current !== revision.current) return
    if (historical) setHistoryAt(at)
    setPreview(data); setMode(data.suggested_mode)
    setSelected(historical ? [] : data.items.map(item => item.id)); setHistoryConfirmed(false); changed()
  }
  async function create() {
    const context = mode === 'neutral' ? [] : (preview?.items ?? []).filter(item => selected.includes(item.id))
      .map(({ id, version }) => ({ id, version }))
    const next = await api<Essay>(base, { method: 'POST', body: {
      request_key: requestKey.current, run_id: runId, goal, mode, pages, context,
      ...(historical ? { context_mode: 'historical', history_at: historyAt, history_token: preview?.history_token,
        source_essay_id: sourceEssay || null } : {}),
    } })
    revision.current++; setEssayId(next.id); setEssay(next); setHidden([]); setConfirm(false)
    setEssays(old => [next, ...old.filter(item => item.id !== next.id)])
    requestKey.current = crypto.randomUUID()
  }
  function openChunk(id: string, quote?: string | null) {
    if (!essay) return
    void action(async () => {
      const chunk = await api<Chunk>(`/books/${bookId}/work/${essay.run_id}/chunks/${id}`)
      const index = quote ? chunk.content.indexOf(quote) : 0
      openSource(chunk.section_id, chunk.start_char + (index > 0 ? Array.from(chunk.content.slice(0, index)).length : 0))
    })
  }
  function selectEssay(id: string) { revision.current++; setEssayId(id); setEssay(undefined); setHidden([]); setConfirm(false) }

  return <section className="work-panel reading-panel" aria-label="Персональное чтение">
    <h4>Персональное чтение</h4>
    <button type="button" onClick={() => { setHistorical(!historical); setHistoryAt(''); setDateInput('');
      setSourceEssay(''); setEventOffset(0); invalidate() }}>
      {historical ? 'Вернуться к текущему чтению' : 'Перечитывая себя'}</button>
    {!runs.length ? <p>Сначала запустите анализ произведения и дождитесь его готовности.</p> :
      <form className="library-form" onSubmit={event => { event.preventDefault(); void action(create) }}>
        <label>Версия анализа<select value={runId} onChange={event => { setRunId(event.target.value); invalidate() }}>
          {runs.map(run => <option key={run.id} value={run.id}>Версия {run.version}</option>)}
        </select></label>
        <label>Цель чтения<input maxLength={500} placeholder="Общее понимание" value={goal}
          onChange={event => { setGoal(event.target.value); invalidate() }} /></label>
        {historical && <fieldset><legend>Прошлый портрет</legend>
          <p>Выберите событие или дату. Срез отражает сохранённое представление ассистента.</p>
          <label>Событие истории<select value={historyAt} onChange={e => { setHistoryAt(e.target.value); setDateInput(''); invalidate() }}>
            <option value="">Выберите событие или дату ниже</option>
            {events?.events.map((event, i) => <option key={event.at + i} value={event.at}>{new Date(event.at).toLocaleString('ru-RU')} · {eventLabels[event.action] ?? event.action}</option>)}
          </select></label>
          {eventError && <p role="alert">{eventError} <button type="button" onClick={() => setEventRetry(n => n+1)}>Повторить загрузку событий</button></p>}
          {events && <div><button type="button" disabled={!eventOffset} onClick={() => setEventOffset(n => Math.max(0, n-50))}>Новее</button>
            <button type="button" disabled={eventOffset+50 >= events.total} onClick={() => setEventOffset(n => n+50)}>Раньше</button></div>}
          <DateField label="Дата и время портрета" type="datetime-local" value={dateInput} onChange={value => {
            setDateInput(value); setHistoryAt(''); invalidate() }} />
          <label>Исходное эссе (необязательно)<select value={sourceEssay} onChange={e => { setSourceEssay(e.target.value); setHistoryConfirmed(false); changed() }}>
            <option value="">Без исходного эссе</option>{essays.filter(e => e.status === 'ready').map(e => <option key={e.id} value={e.id}>
              {new Date(e.created_at).toLocaleString('ru-RU')} · анализ v{e.settings.run_version}</option>)}
          </select></label>
        </fieldset>}
        <button type="button" disabled={busy || !runId} onClick={() => void action(loadPreview)}>Подобрать контекст</button>
        {preview && <>{historical && <p>Срез {new Date(historyAt).toLocaleString('ru-RU')} · анализ v{preview.run_version} ·
          {' '}{preview.history_complete ? 'история полна' : 'история неполна'}. Текущий портрет автоматически не используется.</p>}
          <p>Рекомендация: {modes[preview.suggested_mode]}. {preview.reason}</p>
          <label>Персонализация<select value={mode} onChange={event => { setMode(event.target.value as Mode); changed() }}>
            {(Object.keys(modes) as Mode[]).map(value => <option key={value} value={value}>{modes[value]}</option>)}
          </select></label>
          {mode !== 'neutral' && <fieldset><legend>Контекст портрета</legend>
            {!preview.items.length && <p>Контекст отсутствует. Чтение будет нейтральным по содержанию.</p>}
            {preview.items.map(item => <label key={item.id}><input type="checkbox" checked={selected.includes(item.id)}
              onChange={event => { setSelected(old => event.target.checked ? [...old, item.id] : old.filter(id => id !== item.id)); setHistoryConfirmed(false); changed() }} />
              {origins[item.origin]} · {origins[item.confirmation]} · v{item.version} · {item.content}
              {historical && item.sources?.map(s => <small key={s.id}>Основание · {s.text ?? s.excerpt ?? 'Недоступно'}</small>)}</label>)}
          </fieldset>}
          {historical && <label><input type="checkbox" checked={historyConfirmed} onChange={e => setHistoryConfirmed(e.target.checked)} />
            Подтверждаю выбранный контекст и режим для этого чтения</label>}
        </>}
        <label>Объём<select value={pages} onChange={event => { setPages(event.target.value as Pages); changed() }}>
          <option value="1-2">1–2 страницы</option><option value="3-4">3–4 страницы</option><option value="5-6">5–6 страниц</option>
        </select></label>
        <small>Ориентир — 275 слов основного текста на страницу.</small>
        <button disabled={busy || !preview || historical && (!historyConfirmed || mode !== 'neutral' && !selected.length)}>Создать эссе</button>
      </form>}
    {error && <p role="alert">{error}</p>}
    <ReadingComparison bookId={bookId} essays={essays} openSource={openSource} openPortrait={openPortrait} />
    <h5>История чтений</h5>
    {essays.length ? <ul>{essays.map(item => <li key={item.id}><button onClick={() => selectEssay(item.id)}>
      {new Date(item.created_at).toLocaleString('ru-RU')} · {item.historical_at ? 'Повторное чтение · ' : ''}{modes[item.settings.mode]} · {item.settings.pages} · {phases[item.phase]}
    </button></li>)}</ul> : <p>Чтений пока нет.</p>}
    {essay && <article className="reading-result">
      <h5>Эссе · {modes[essay.settings.mode]}</h5>
      <p>Цель: {essay.settings.goal} · анализ v{essay.settings.run_version} · {essay.settings.generator}</p>
      {isFullReading(essay.settings.generator) && <p>Книга v{essay.settings.book_version} · {essay.settings.model} ·
        {' '}{essay.settings.style} · {essay.settings.execution === 'fixture' ? 'локальная проверка' : 'внешнее чтение'}</p>}
      {essay.historical_at && <p>Повторное чтение · портрет {new Date(essay.historical_at).toLocaleString('ru-RU')} ·
        {' '}{essay.history_complete ? 'полная история' : 'неполная история'}{essay.source_essay_id && ' · связано с исходным эссе'}</p>}
      <p role="status">{phases[essay.phase]} · {essay.status === 'failed' ? 'Ошибка' : essay.status === 'ready' ? 'Готово' : 'В обработке'}</p>
      <details><summary>Снимок контекста ({essay.context.length})</summary>
        {essay.context.map(item => <div key={item.id}><p>{origins[item.origin]} · {origins[item.confirmation]} · v{item.version} · {item.content}</p>
          {item.sources?.map(s => <p key={s.id}>Основание · {s.text ?? s.excerpt ?? 'Недоступно'}</p>)}</div>)}
      </details>
      {essay.status === 'failed' && <><p role="alert">{essay.error_code}</p>{isFullReading(essay.settings.generator) ?
        <p>Состояние и продолжение доступны в плане полного чтения.</p> : essay.generation_attempts >= 2 ?
        <p>Лимит генерации исчерпан. Можно создать новое эссе.</p> : <button disabled={busy} onClick={() => void action(async () => {
        const next = await api<Essay>(`${base}/${essay.id}/retry`, { method: 'POST' }); setEssay(next)
      })}>Повторить задание</button>}</>}
      {essay.result && <><p>Основной текст · {essay.result.words} слов · диапазон {essay.result.range.join('–')}</p>
        {essay.result.short_source && <p>Источник слишком короткий для выбранного объёма.</p>}
        <fieldset><legend>Показывать ремарки</legend>{Object.entries(labels).map(([key, label]) => <label key={key}>
          <input type="checkbox" checked={!hidden.includes(key)} onChange={event => setHidden(old =>
            event.target.checked ? old.filter(k => k !== key) : [...old, key])} />{label}</label>)}</fieldset>
        {essay.result.paragraphs.map((paragraph, index) => <section key={index} className="reading-paragraph">
          <p>{paragraph.text}</p>
          <SelectionActions selection={{ essay_id: essay.id, paragraph: index, note_index: null }} />
          {isFullReading(essay.settings.generator) && <FullDiscussion bookId={bookId} essayId={essay.id} paragraph={index} />}
          <div className="reading-notes">
            {essay.result!.notes.filter(note => note.paragraph === index && !hidden.includes(note.kind)).map((note, i) =>
              <aside key={i}><strong>{labels[note.kind]} · {note.provenance}</strong><p>{note.text}</p>
                {(note.quote || note.translation) && <div className="reading-note-evidence">
                  {note.quote && <q>{note.quote}</q>}{note.translation && <p>Перевод: {note.translation}</p>}
                  {note.chunk_id && <button onClick={() => openChunk(note.chunk_id!, note.quote)}>Открыть источник</button>}
                </div>}
                {!note.quote && !note.translation && note.chunk_id &&
                  <button onClick={() => openChunk(note.chunk_id!)}>Открыть источник</button>}
                <SelectionActions selection={{ essay_id: essay.id, paragraph: index, note_index: essay.result!.notes.indexOf(note) }} />
                {isFullReading(essay.settings.generator) && <FullDiscussion bookId={bookId} essayId={essay.id} paragraph={index} noteIndex={essay.result!.notes.indexOf(note)} />}
              </aside>)}
            {paragraph.sources.map(id => <button key={id} onClick={() => openChunk(id)}>Источник абзаца</button>)}
          </div>
        </section>)}
        {essay.result.limitations.map((text, i) => <p key={i}><small>{text}</small></p>)}
        {createPortal(<div id="essay-print-root">
          <h1>Персональное эссе</h1>
          <p>{essay.settings.goal}</p>
          {essay.result.paragraphs.map((paragraph, index) => <section key={index}>
            <p>{paragraph.text}</p>
            {essay.result!.notes.filter(note => note.paragraph === index).map((note, i) =>
              <aside key={i}><strong>{labels[note.kind]} · {note.provenance}</strong><p>{note.text}</p>
                {note.quote && <blockquote>{note.quote}</blockquote>}
                {note.translation && <p>Перевод: {note.translation}</p>}
              </aside>)}
          </section>)}
          {essay.result.limitations.map((text, i) => <p key={i}>{text}</p>)}
        </div>, document.body)}
        <a href={`/api${base}/${essay.id}/markdown`} download>Экспорт Markdown</a>
        <button onClick={() => window.print()}>Печать</button>
      </>}
      {confirm ? <p>Удалить эссе, связанные обсуждения и сохранённые записи? <button disabled={busy} onClick={() => void action(async () => {
        await api<void>(`${base}/${essay.id}`, { method: 'DELETE' }); revision.current++
        setEssayId(''); setEssay(undefined); setConfirm(false); setEssays(old => old.filter(e => e.id !== essay.id))
      })}>Подтвердить удаление эссе</button> <button onClick={() => setConfirm(false)}>Отмена</button></p> :
        <button onClick={() => setConfirm(true)}>Удалить эссе</button>}
    </article>}
  </section>
}
