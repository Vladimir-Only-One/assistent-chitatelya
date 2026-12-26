import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { api, errorText } from '../api'

type Mode = 'neutral' | 'moderate'
type Check = 'facts' | 'references' | 'quotes' | 'interpretations' | 'context'
type Rating = Record<Check, boolean> & { usefulness: number; coherence: number; explanation: string }
type Evaluation = Record<Mode, Rating> & { decision: 'accept' | 'review' | 'reject'; notes: string }
type Usage = { usage_id: string; request_sha256: string; model: string; policy_version: string; price_version: string
  created_at: string; input_tokens: number; output_tokens: number; cached_tokens: number; reserved_usd: string; accounted_usd: string }
type Comparison = { id: string; manifest_sha256: string; version: number; neutral_answer: string; moderate_answer: string
  neutral_answer_sha256: string; moderate_answer_sha256: string; evaluation: Evaluation | null
  metadata: { goal: string; provenance: string; response_authenticated: boolean; fragments: { id: string; text: string }[]
    selected_context: string; modes: Record<Mode, Usage> } }
type DraftRating = Record<Check, string> & { usefulness: string; coherence: string; explanation: string }
type Draft = Record<Mode, DraftRating> & { decision: string; notes: string }

const modes: Mode[] = ['neutral', 'moderate']
const labels = { neutral: 'Нейтральный', moderate: 'Умеренный' }
const checks: [Check, string][] = [['facts', 'Факты'], ['references', 'Ссылки на фрагменты'],
  ['quotes', 'Точность цитат'], ['interpretations', 'Отделение интерпретаций'], ['context', 'Контекст и цель']]

function draftFrom(e: Evaluation | null): Draft {
  function rating(mode: Mode): DraftRating {
    const r = e?.[mode]
    return { usefulness: r ? String(r.usefulness) : '', coherence: r ? String(r.coherence) : '',
      explanation: r?.explanation ?? '', facts: r ? String(r.facts) : '', references: r ? String(r.references) : '',
      quotes: r ? String(r.quotes) : '', interpretations: r ? String(r.interpretations) : '', context: r ? String(r.context) : '' }
  }
  return { neutral: rating('neutral'), moderate: rating('moderate'), decision: e?.decision ?? '', notes: e?.notes ?? '' }
}

function renderReferences(text: string): ReactNode {
  return text.replace(/\*\*/g, '').split(/(F[1-4])/g).map((part, i) =>
    /^F[1-4]$/.test(part) ? <a key={i} href={'#quality-' + part}>{part}</a> : part)
}

function mentions(text: string) {
  const refs = [...new Set(text.match(/F[1-4]/g) ?? [])].sort().join(', ') || 'нет'
  return { refs, warnings: (text.match(/предупрежд\p{L}*/giu) ?? []).length,
    risks: (text.match(/риск\p{L}*/giu) ?? []).length }
}

export function QualityComparison() {
  const [list, setList] = useState<{ id: string }[] | null>(null)
  const [item, setItem] = useState<Comparison | null>(null)
  const [draft, setDraft] = useState<Draft>(() => draftFrom(null))
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  function show(row: Comparison) { setItem(row); setDraft(draftFrom(row.evaluation)) }
  async function load(id: string) {
    setError(''); setMessage(''); setBusy(true)
    try { show(await api<Comparison>('/quality-comparisons/' + id)) }
    catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }
  async function refresh() {
    setError('')
    try {
      const rows = await api<{ id: string }[]>('/quality-comparisons')
      setList(rows)
      if (rows[0]) await load(rows[0].id)
      else setItem(null)
    } catch (e) { setError(errorText(e)) }
  }
  useEffect(() => { void refresh() }, [])

  function change(mode: Mode, key: keyof DraftRating, value: string) {
    setDraft(old => ({ ...old, [mode]: { ...old[mode], [key]: value } }))
  }
  async function save(event: FormEvent) {
    event.preventDefault()
    if (!item) return
    const rating = (mode: Mode): Rating => {
      const r = draft[mode]
      return { usefulness: Number(r.usefulness), coherence: Number(r.coherence), facts: r.facts === 'true',
        references: r.references === 'true', quotes: r.quotes === 'true', interpretations: r.interpretations === 'true',
        context: r.context === 'true', explanation: r.explanation.trim() }
    }
    if (modes.some(m => !draft[m].usefulness || !draft[m].coherence || !draft[m].explanation.trim()
      || checks.some(([k]) => !draft[m][k])) || !draft.decision) {
      setError('Заполните оценки, проверки и пояснения для обоих ответов.'); return
    }
    setBusy(true); setError(''); setMessage('')
    try {
      const row = await api<Comparison>('/quality-comparisons/' + item.id + '/evaluation', { method: 'PUT',
        body: { version: item.version, neutral: rating('neutral'), moderate: rating('moderate'),
          decision: draft.decision, notes: draft.notes } })
      show(row); setMessage('Оценка сохранена.')
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }
  async function remove() {
    if (!item || !window.confirm('Удалить локальную копию сравнения и оценку?')) return
    setBusy(true); setError(''); setMessage('')
    try {
      await api('/quality-comparisons/' + item.id + '?version=' + item.version + '&confirmed=true', { method: 'DELETE' })
      setItem(null); await refresh(); setMessage('Сравнение удалено.')
    } catch (e) { setError(errorText(e)) }
    finally { setBusy(false) }
  }

  return <section className="panel quality-review">
    <h2>Оценка пилота ИИ</h2>
    {error && <p className="notice error" role="alert">{error} <button type="button" onClick={() => void refresh()}>Обновить</button></p>}
    {message && <p role="status">{message}</p>}
    {list === null && !error && <p role="status">Загрузка…</p>}
    {list?.length === 0 && <p>Сравнение ещё не импортировано. Используйте локальный скрипт импорта.</p>}
    {item && <>
      {list && list.length > 1 && <label>Сравнение <select value={item.id} onChange={e => void load(e.target.value)}>
        {list.map(r => <option key={r.id} value={r.id}>{r.id}</option>)}</select></label>}
      <p><strong>Цель:</strong> {item.metadata.goal}</p>
      <p>Модель {item.metadata.modes.neutral.model} · {new Date(item.metadata.modes.neutral.created_at).toLocaleString('ru-RU')}</p>
      <p>Политика {item.metadata.modes.neutral.policy_version} · цены {item.metadata.modes.neutral.price_version}</p>
      <p className="notice">Ответы импортированы из локальных файлов. Хеш запроса не подтверждает подлинность текста ответа.</p>
      <h3>Исходный текст «Фонарь на переправе»</h3>
      <ul>{item.metadata.fragments.map(f => <li key={f.id} id={'quality-' + f.id}><strong>{f.id}</strong> · {f.text}</li>)}</ul>
      <h3>Сравнение ответов</h3>
      <div className="quality-columns">{modes.map(mode => {
        const u = item.metadata.modes[mode]
        return <article key={mode} className="quality-card">
          <h4>{labels[mode]}</h4>
          <p>Контекст · {mode === 'neutral' ? 'не передавался' : item.metadata.selected_context}</p>
          <div className="quality-answer">{renderReferences(item[mode === 'neutral' ? 'neutral_answer' : 'moderate_answer'])}</div>
          <p className="operation">Токены {u.input_tokens} / {u.output_tokens} · учтено {u.accounted_usd} USD</p>
          <p className="operation">Хеш запроса {u.request_sha256}</p>
        </article>
      })}</div>
      <h3>Наблюдаемые акценты</h3>
      {modes.map(mode => {
        const m = mentions(item[mode === 'neutral' ? 'neutral_answer' : 'moderate_answer'])
        return <p key={mode}>{labels[mode]} · ссылки {m.refs} · упоминания «предупрежд…» {m.warnings},
          «риск…» {m.risks}</p>
      })}
      <p>Подсчёт слов не доказывает эффект персонализации. Содержательное различие оцените вручную.</p>
      <form onSubmit={e => void save(e)}>
        <h3>Ручная оценка</h3>
        <div className="quality-columns">{modes.map(mode => <fieldset key={mode} disabled={busy}>
          <legend>{labels[mode]}</legend>
          {(['usefulness', 'coherence'] as const).map(key => <label key={key}>
            {key === 'usefulness' ? 'Полезность' : 'Связность'}
            <select required value={draft[mode][key]} onChange={e => change(mode, key, e.target.value)}>
              <option value="">Выберите 0–2</option>{[0, 1, 2].map(n => <option key={n} value={n}>{n}</option>)}
            </select></label>)}
          {checks.map(([key, title]) => <label key={key}>{title}
            <select required value={draft[mode][key]} onChange={e => change(mode, key, e.target.value)}>
              <option value="">Не проверено</option><option value="true">Проверка пройдена</option>
              <option value="false">Есть замечания</option>
            </select></label>)}
          <label>Пояснение со ссылками<textarea required maxLength={3000} value={draft[mode].explanation}
            onChange={e => change(mode, 'explanation', e.target.value)} /></label>
        </fieldset>)}</div>
        <label>Итог по паре<select required value={draft.decision}
          onChange={e => setDraft({ ...draft, decision: e.target.value })}>
          <option value="">Выберите решение</option><option value="accept">Принять</option>
          <option value="review">Нужна проверка</option><option value="reject">Отклонить</option>
        </select></label>
        <label>Замечания по паре<textarea maxLength={3000} value={draft.notes}
          onChange={e => setDraft({ ...draft, notes: e.target.value })} /></label>
        <button className="button" disabled={busy} type="submit">Сохранить оценку</button>
      </form>
      <div className="quality-actions"><a href={'/api/quality-comparisons/' + item.id + '/export'}>Экспорт JSON</a>
        <button className="button danger" disabled={busy} onClick={() => void remove()}>Удалить сравнение</button></div>
    </>}
  </section>
}
