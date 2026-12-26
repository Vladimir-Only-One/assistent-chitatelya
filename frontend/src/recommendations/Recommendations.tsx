import { useEffect, useState } from 'react'
import { api, errorText } from '../api'
import type { Topic } from '../interests/types'
import type { Entry, Reason, Run, Settings, Source, SourceKind } from './types'
import './recommendations.css'

const sourceLabels: Record<SourceKind, string> = {
  book: 'Книга', knowledge: 'Элемент карты', interest: 'Интерес', portrait: 'Портрет',
  edge: 'Связь карты', connection: 'Связь книг',
}
const basisLabels: Record<Reason['basis'], string> = {
  goal: 'Совпадение с целью', selected: 'Выбранный интерес',
  interest: 'Совпадение с интересом', portrait: 'Совпадение с разрешённым элементом портрета',
}
const defaults: Settings = { use_interests: false, use_portrait: false, interest_ids: [], version: 0 }

export function Recommendations({ openSource }: { openSource: (kind: SourceKind, id: string) => void }) {
  const [settings, setSettings] = useState<Settings>(defaults)
  const [draft, setDraft] = useState<Settings>(defaults)
  const [topics, setTopics] = useState<Topic[]>([])
  const [run, setRun] = useState<Run | null>(null)
  const [decisions, setDecisions] = useState<Entry[]>([])
  const [goal, setGoal] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const [rejecting, setRejecting] = useState<string>()
  const [reason, setReason] = useState('')
  const dirty = JSON.stringify(settings) !== JSON.stringify(draft)

  useEffect(() => {
    let active = true
    setLoading(true)
    Promise.all([api<Settings>('/recommendations/settings'), api<Topic[]>('/interests'),
      api<Run | null>('/recommendations/latest'), api<Entry[]>('/recommendations/decisions')])
      .then(([s, t, r, d]) => {
        if (active) { setSettings(s); setDraft(s); setTopics(t); setRun(r); setDecisions(d) }
      }).catch(e => { if (active) setError(errorText(e)) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [revision])

  async function act(action: () => Promise<void>) {
    setBusy(true); setError('')
    try { await action() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  function refresh() { setRevision(v => v + 1) }
  function saveSettings() {
    void act(async () => {
      const s = await api<Settings>('/recommendations/settings', { method: 'PUT', body: draft })
      setSettings(s); setDraft(s); refresh()
    })
  }
  function generate() {
    void act(async () => {
      const r = await api<Run>('/recommendations/runs', { method: 'POST', body: { goal } })
      setRun(r); setRejecting(undefined); refresh()
    })
  }
  function decide(item: Entry, state: Entry['state'], explanation = '') {
    void act(async () => {
      await api<Run>('/recommendations/entries/' + item.id + '/decision', { method: 'PUT',
        body: { version: item.decision_version, state, reason: explanation } })
      setRejecting(undefined); setReason(''); refresh()
    })
  }
  function toggleTopic(id: string) {
    setDraft(d => ({ ...d, interest_ids: d.interest_ids.includes(id)
      ? d.interest_ids.filter(x => x !== id) : [...d.interest_ids, id] }))
  }
  function open(s: Source) { openSource(s.kind, s.id) }
  const card = (item: Entry) => <article className="recommendation-card" key={item.id}>
    <small>Рекомендация · {sourceLabels[item.target_kind]} · {item.state === 'saved' ? 'Сохранена' :
      item.state === 'rejected' ? 'Отклонена' : 'Предложена'}</small>
    <h3>{item.title ?? 'Источник недоступен'}</h3>
    {item.insufficient && <p role="status">Часть исходных оснований изменилась или недоступна. Данных для полного объяснения недостаточно.</p>}
    {item.reasons.length > 0 && <ul>{item.reasons.map((r, i) => <li key={i}>
      {basisLabels[r.basis]} · <button onClick={() => open(r)}>{sourceLabels[r.kind]} · {r.label}</button>
      {r.context && <> · <button onClick={() => open(r.context!)}>{sourceLabels[r.context.kind]} · {r.context.label}</button></>}
      {r.excerpt && <p>Основание · {r.excerpt}</p>}
    </li>)}</ul>}
    {item.decision_reason && <p>Причина решения · {item.decision_reason}</p>}
    {item.available && <button onClick={() => openSource(item.target_kind, item.target_id)}>Открыть источник</button>}{' '}
    {item.state === 'none' && <>
      <button disabled={busy || !item.available || !item.reasons.length} onClick={() => decide(item, 'saved')}>Сохранить</button>{' '}
      <button disabled={busy} onClick={() => { setRejecting(item.id); setReason('') }}>Отклонить</button>
    </>}
    {item.state === 'saved' && <>
      <button disabled={busy} onClick={() => decide(item, 'none')}>Убрать из сохранённых</button>{' '}
      <button disabled={busy} onClick={() => { setRejecting(item.id); setReason('') }}>Отклонить</button>
    </>}
    {item.state === 'rejected' && <button disabled={busy} onClick={() => decide(item, 'none')}>Отменить отказ</button>}
    {rejecting === item.id && <form onSubmit={e => { e.preventDefault(); decide(item, 'rejected', reason) }}>
      <label>Причина отказа (необязательно)<textarea maxLength={1000} value={reason} onChange={e => setReason(e.target.value)} /></label>
      <button disabled={busy}>Подтвердить отказ</button>{' '}
      <button type="button" onClick={() => setRejecting(undefined)}>Отмена</button>
    </form>}
  </article>

  return <section className="recommendations">
    <h2>Рекомендации</h2>
    <p>Подбор использует доступные локальные книги и подтверждённые записи. Совпадения помогают выбрать направление чтения.</p>
    {error && <p role="alert">{error} <button onClick={refresh}>Обновить</button></p>}
    {loading && <p role="status">Загрузка…</p>}
    <fieldset><legend>Персональный контекст</legend>
      <label><input type="checkbox" checked={draft.use_interests} onChange={e => setDraft(d => ({
        ...d, use_interests: e.target.checked, interest_ids: e.target.checked ? d.interest_ids : [],
      }))} /> Учитывать интересы</label>
      {draft.use_interests && <><p>Выберите интересы. Без выбора используются темы с положительной оценкой.</p>
        <div className="recommendation-topics">{topics.filter(t => !['not_interested', 'do_not_discuss'].includes(t.preference?.status ?? '')).map(t =>
          <label key={t.id}><input type="checkbox" checked={draft.interest_ids.includes(t.id)}
            onChange={() => toggleTopic(t.id)} /> {t.name}</label>)}</div>
        {draft.interest_ids.filter(id => !topics.some(t => t.id === id && !['not_interested', 'do_not_discuss'].includes(t.preference?.status ?? '')))
          .map(id => <p key={id}>Выбранный интерес недоступен. <button onClick={() => toggleTopic(id)}>Убрать из выбора</button></p>)}</>}
      <label><input type="checkbox" checked={draft.use_portrait} onChange={e => setDraft(d => ({ ...d, use_portrait: e.target.checked }))} />
        {' '}Учитывать разрешённые элементы портрета</label>
      <button disabled={busy || !dirty} onClick={saveSettings}>Сохранить настройки</button>
    </fieldset>
    <form onSubmit={e => { e.preventDefault(); generate() }}>
      <label>Цель чтения<input required maxLength={500} value={goal} onChange={e => setGoal(e.target.value)} /></label>
      <button disabled={busy || loading || dirty || !goal.trim()}>Подобрать</button>
      {dirty && <p>Сначала сохраните настройки.</p>}
    </form>
    {run && <section><h3>Подбор · {run.goal}</h3>
      {!run.items.length && <p>Недостаточно данных для рекомендаций по этой цели. Попробуйте другую цель или добавьте подтверждённые источники.</p>}
      {run.items.map(x => card(x))}
    </section>}
    <section><h3>Сохранённые решения</h3>
      {!decisions.length && <p>Сохранений и отказов пока нет.</p>}
      {decisions.map(card)}
    </section>
  </section>
}
