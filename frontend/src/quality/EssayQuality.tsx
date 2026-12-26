import { useEffect, useState, type FormEvent } from 'react'
import { api, errorText } from '../api'

type Mode = 'neutral' | 'moderate'
type Check = 'facts' | 'references' | 'quotes' | 'interpretations' | 'context'
type State = 'pending' | 'pass' | 'issues'
type Rating = Record<Check, State> & { usefulness: number | null; coherence: number | null
  comments: string; fragments: string[] }
type Evaluation = Record<Mode, Rating> & { decision: string | null; differences: string }
type Chunk = { id: string; content: string; section_id: string; version: number }
type Material = { settings: { goal: string }; chunks: Chunk[]; context: { id: string; version: number; content: string }[] }
type Draft = { paragraphs: { text: string; sources: string[] }[]
  notes: { paragraph: number; kind: string; text: string; chunk_id: string | null; context_id: string | null }[]
  limitations: string[] }
type Auto = { passed: boolean; words: number; code?: string; missing_sources: { note: number; paragraph: number; kind: string }[] }
type Usage = { model: string; input_tokens: number; output_tokens: number; accounted_usd: string
  request_sha256: string; automatic: Auto; status: string }
type Review = { id: string; version: number; evaluation: Evaluation | null; manifest_sha256: string
  metadata: { response_authenticated: boolean; material: Record<Mode, Material>; modes: Record<Mode, Usage>
    correction_test: string }; answers: Record<Mode, Draft> }

const modes: Mode[] = ['neutral', 'moderate']
const labels = { neutral: 'Нейтральное', moderate: 'Умеренное' }
const checks: [Check, string][] = [['facts', 'Факты'], ['references', 'Ссылки'], ['quotes', 'Цитаты'],
  ['interpretations', 'Отделение интерпретаций'], ['context', 'Цель и контекст']]

function blank(): Rating {
  return { usefulness: null, coherence: null, facts: 'pending', references: 'pending', quotes: 'pending',
    interpretations: 'pending', context: 'pending', comments: '', fragments: [] }
}
function initial(): Evaluation { return { neutral: blank(), moderate: blank(), decision: null, differences: '' } }
function short(id: string) { return 'Фрагмент ' + (Number(id.slice(-2)) || id) }

export function EssayQuality() {
  const [item, setItem] = useState<Review | null>(null)
  const [draft, setDraft] = useState<Evaluation>(initial)
  const [source, setSource] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  function show(row: Review) { setItem(row); setDraft(row.evaluation ?? initial()) }
  async function load() {
    try {
      const rows = await api<{ id: string }[]>('/essay-quality')
      if (rows[0]) show(await api<Review>('/essay-quality/' + rows[0].id))
      else { setItem(null); setDraft(initial()) }
    } catch (e) { setError(errorText(e)) }
  }
  useEffect(() => { void load() }, [])

  async function importPair(event: FormEvent) {
    event.preventDefault()
    setBusy(true); setError(''); setMessage('')
    try {
      const result = await api<{ id: string; created: boolean }>('/essay-quality/import',
        { method: 'POST', body: { source: source.trim() } })
      show(await api<Review>('/essay-quality/' + result.id))
      setMessage(result.created ? 'Исходная пара импортирована.' : 'Эта пара уже импортирована.')
      setSource('')
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }
  function change(mode: Mode, patch: Partial<Rating>) {
    setDraft(old => ({ ...old, [mode]: { ...old[mode], ...patch } }))
  }
  async function save(event: FormEvent) {
    event.preventDefault()
    if (!item) return
    setBusy(true); setError(''); setMessage('')
    try {
      show(await api<Review>('/essay-quality/' + item.id + '/evaluation',
        { method: 'PUT', body: { version: item.version, ...draft } }))
      setMessage('Оценка сохранена.')
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }
  async function remove() {
    if (!item || !window.confirm('Удалить локальную копию пары и оценку? Журнал расходов сохранится.')) return
    setBusy(true); setError(''); setMessage('')
    try {
      await api('/essay-quality/' + item.id + '?version=' + item.version + '&confirmed=true', { method: 'DELETE' })
      await load(); setMessage('Оценка и локальная копия удалены. Журнал расходов сохранён.')
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }
  return <section className="panel quality-review essay-quality">
    <h2>Оценка эссе 12.2</h2>
    <p>Локальная проверка исходной пары. Решение не разрешает внешние запросы.</p>
    {error && <p role="alert" className="notice error">{error} <button onClick={() => void load()}>Обновить</button></p>}
    {message && <p role="status">{message}</p>}
    <form onSubmit={e => void importPair(e)}>
      <label>Абсолютный путь к папке исходного пилота
        <input required maxLength={1024} value={source} onChange={e => setSource(e.target.value)} />
      </label>
      <button className="button" disabled={busy || !source.trim()}>Импортировать пару</button>
    </form>
    {item && <>
      <p className="notice">Хеши подтверждают связь с планом и журналом, но не подлинность текста ответа.</p>
      <p>План {item.manifest_sha256}</p>
      <h3>Исходный текст и цель</h3>
      <p>{item.metadata.material.neutral.settings.goal}</p>
      <ol>{item.metadata.material.neutral.chunks.map(c =>
        <li key={c.id} id={'essay-' + c.id}><strong>{short(c.id)}</strong> · {c.content}</li>)}</ol>
      <p>Выбранный контекст · {item.metadata.material.moderate.context.map(c => c.content).join('; ')}</p>
      <p>Нейтральный режим использует пустой контекст.</p>
      <div className="quality-columns">{modes.map(mode => {
        const usage = item.metadata.modes[mode], answer = item.answers[mode]
        return <article className="quality-card" key={mode}>
          <h3>{labels[mode]} эссе</h3>
          <p>Автопроверка · {usage.automatic.passed ? 'пройдена' : 'отклонено'}. Слов {usage.automatic.words}</p>
          {!usage.automatic.passed && <p className="notice error">Исходный дефект сохраняется.
            {usage.automatic.missing_sources.map(n => ` Ремарка ${n.kind}, абзац ${n.paragraph + 1}, без chunk_id.`)}</p>}
          {answer.paragraphs.map((p, i) => <p key={i}>{p.text}<br />
            {p.sources.map(id => <a key={id} href={'#essay-' + id}>{short(id)} </a>)}</p>)}
          <h4>Ремарки</h4>
          <ul>{answer.notes.map((n, i) => <li key={i}>{n.kind} · абзац {n.paragraph + 1} · {n.text} {' '}
            {n.chunk_id ? <a href={'#essay-' + n.chunk_id}>{short(n.chunk_id)}</a> : <strong>Нет ссылки</strong>}
          </li>)}</ul>
          <p>Ограничения · {answer.limitations.join('; ')}</p>
          <p className="operation">{usage.model} · {usage.input_tokens} / {usage.output_tokens} токенов · {usage.accounted_usd} USD</p>
          <p className="operation">Запрос {usage.request_sha256}</p>
        </article>
      })}</div>
      <p className="notice">{item.metadata.correction_test}</p>
      <form onSubmit={e => void save(e)}>
        <h3>Ручная оценка</h3>
        <div className="quality-columns">{modes.map(mode => <fieldset key={mode} disabled={busy}>
          <legend>{labels[mode]}</legend>
          {(['usefulness', 'coherence'] as const).map(key => <label key={key}>
            {key === 'usefulness' ? 'Полезность' : 'Связность'}
            <select value={draft[mode][key] ?? ''} onChange={e => change(mode,
              { [key]: e.target.value === '' ? null : Number(e.target.value) })}>
              <option value="">Не оценено</option>{[0, 1, 2].map(n => <option key={n}>{n}</option>)}
            </select></label>)}
          {checks.map(([key, title]) => <label key={key}>{title}
            <select value={draft[mode][key]} onChange={e => change(mode, { [key]: e.target.value as State })}>
              <option value="pending">Не проверено</option><option value="pass">Проверено</option>
              <option value="issues">Есть замечания</option>
            </select></label>)}
          <p>Фрагменты для комментария</p>
          {item.metadata.material.neutral.chunks.map(c => <label className="fragment-choice" key={c.id}>
            <input type="checkbox" checked={draft[mode].fragments.includes(c.id)} onChange={e => change(mode,
              { fragments: e.target.checked ? [...draft[mode].fragments, c.id] : draft[mode].fragments.filter(id => id !== c.id) })} />
            {short(c.id)}</label>)}
          <label>Комментарий<textarea maxLength={3000} value={draft[mode].comments}
            onChange={e => change(mode, { comments: e.target.value })} /></label>
          {draft[mode].fragments.length > 0 && <p>Ссылки к комментарию · {draft[mode].fragments.map(id =>
            <a key={id} href={'#essay-' + id}>{short(id)} </a>)}</p>}
        </fieldset>)}</div>
        <label>Различия персонализации<textarea maxLength={3000} value={draft.differences}
          onChange={e => setDraft({ ...draft, differences: e.target.value })} /></label>
        <p>Одна пара не доказывает устойчивый эффект персонализации.</p>
        <label>Решение по паре<select value={draft.decision ?? ''} onChange={e =>
          setDraft({ ...draft, decision: e.target.value || null })}>
          <option value="">Не принято</option><option value="accept_research">Принять для дальнейшего исследования</option>
          <option value="revise">Доработать</option><option value="reject">Отклонить</option>
        </select></label>
        <button className="button" disabled={busy}>Сохранить оценку</button>
      </form>
      <div className="quality-actions"><a href={'/api/essay-quality/' + item.id + '/export'}>Экспорт JSON</a>
        <button className="button danger" disabled={busy} onClick={() => void remove()}>Удалить оценку</button></div>
    </>}
  </section>
}
