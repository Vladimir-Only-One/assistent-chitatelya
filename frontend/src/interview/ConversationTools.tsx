import { useEffect, useRef, useState } from 'react'
import { api, errorText } from '../api'
import { scenarioLabels, sessionPath, type ConversationView, type Scenario } from './types'

export function ConversationTools({ view, show, locked, initialReflection }: {
  view: ConversationView; show: (view: ConversationView) => void; locked: boolean; initialReflection?: string
}) {
  const { session } = view
  const [changing, setChanging] = useState(false)
  const [scenario, setScenario] = useState<Scenario>(session.scenario ?? 'general')
  const [goal, setGoal] = useState(session.goal ?? '')
  const [saving, setSaving] = useState(false)
  const [kind, setKind] = useState<'question' | 'reflection'>('question')
  const [content, setContent] = useState('')
  const [deleting, setDeleting] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const changeKey = useRef(crypto.randomUUID())
  const saveKey = useRef(crypto.randomUUID())
  useEffect(() => {
    if (initialReflection) document.getElementById(`conversation-reflection-${initialReflection}`)?.scrollIntoView?.()
  }, [initialReflection, view.reflections])
  async function run(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  return <section aria-label="Управление свободной беседой">
    <p>Сценарий · {scenarioLabels[session.scenario ?? 'general']}</p>
    {!changing && session.status !== 'completed' && <button type="button" disabled={locked || busy} onClick={() => {
      setScenario(session.scenario ?? 'general'); setGoal(session.goal ?? ''); setChanging(true); setNotice('')
    }}>Сменить тему или сценарий</button>}
    {changing && <form className="interview-form" onSubmit={e => { e.preventDefault(); void run(async () => {
      show(await api<ConversationView>(sessionPath(session, '/scenario'), { method: 'POST', body: {
        request_key: changeKey.current, version: session.version, scenario, goal,
      } }))
      changeKey.current = crypto.randomUUID(); setChanging(false); setNotice('Тема сохранена.')
    }) }}>
      <label>Новый сценарий<select value={scenario} onChange={e => setScenario(e.target.value as Scenario)}>
        {Object.entries(scenarioLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label>Новая тема или цель<input value={goal} maxLength={300} required={scenario !== 'general'} onChange={e => setGoal(e.target.value)} /></label>
      <button disabled={busy || locked}>Применить тему</button>
      <button type="button" onClick={() => setChanging(false)}>Отмена</button>
    </form>}
    {!!view.scenario_events?.length && <details><summary>История сценариев</summary>
      <ol>{view.scenario_events.map(event => <li key={event.id}>
        {scenarioLabels[event.scenario]} · {event.goal || 'Без цели'} · {new Date(event.created_at).toLocaleString('ru-RU')}
      </li>)}</ol>
    </details>}
    {session.mode === 'free' && <>
      {!saving && <button type="button" disabled={busy} onClick={() => { setSaving(true); setNotice('') }}>Сохранить вопрос или размышление</button>}
      {saving && <form className="interview-form" onSubmit={e => { e.preventDefault(); void run(async () => {
        show(await api<ConversationView>(sessionPath(session, '/reflections'), { method: 'POST', body: {
          request_key: saveKey.current, kind, content,
        } }))
        saveKey.current = crypto.randomUUID(); setSaving(false); setContent(''); setNotice('Запись сохранена.')
      }) }}>
        <label>Тип записи<select value={kind} onChange={e => setKind(e.target.value as 'question' | 'reflection')}>
          <option value="question">Вопрос</option><option value="reflection">Размышление</option>
        </select></label>
        <label>Текст записи<textarea required maxLength={1200} value={content} onChange={e => setContent(e.target.value)} /></label>
        <button disabled={busy || !content.trim()}>Сохранить</button>
        <button type="button" onClick={() => setSaving(false)}>Отмена</button>
      </form>}
      {!!view.reflections?.length && <ul>{view.reflections.map(item => <li key={item.id}
        id={`conversation-reflection-${item.id}`} aria-label={item.id === initialReflection ? 'Выбранная запись' : undefined}>
        <strong>{item.kind === 'question' ? 'Вопрос' : 'Размышление'}</strong> · {item.content}
        {deleting === item.id ? <p>Удалить запись? <button disabled={busy} onClick={() => void run(async () => {
          show(await api<ConversationView>(sessionPath(session, `/reflections/${item.id}`), { method: 'DELETE' }))
          setDeleting(undefined)
        })}>Подтвердить удаление</button> <button onClick={() => setDeleting(undefined)}>Отмена</button></p> :
          <button onClick={() => setDeleting(item.id)}>Удалить запись</button>}
      </li>)}</ul>}
    </>}
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
  </section>
}
