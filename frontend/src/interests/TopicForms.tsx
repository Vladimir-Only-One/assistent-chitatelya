import { type FormEvent, useState } from 'react'

import { api, ApiError, errorText } from '../api'
import { TopicHistory } from './TopicHistory'
import { allowedParents, type InterestStatus, statusLabels, type Topic, type TopicRow } from './types'

const MAX_NAME = 120

function ParentSelect({ id, value, rows, onChange }: { id: string; value: string; rows: TopicRow[]; onChange: (value: string) => void }) {
  return <>
    <label htmlFor={id}>Родительская область</label>
    <select id={id} value={value} onChange={event => onChange(event.target.value)}>
      <option value="">Самостоятельная тема</option>
      {rows.map(({ topic, depth }) => <option key={topic.id} value={topic.id}>
        {'  '.repeat(Math.min(depth, 6))}{topic.name}
      </option>)}
    </select>
  </>
}

function SaveError({ failure, onOpen }: { failure: unknown; onOpen: (id: string) => void }) {
  if (failure === null) return null
  const topicId = failure instanceof ApiError ? failure.topicId : undefined
  return <p className="notice error" role="alert">
    {errorText(failure)} {topicId && <button className="text-button" type="button" onClick={() => onOpen(topicId)}>Открыть существующую тему</button>}
  </p>
}

export function TopicCreator({ rows, initialParent, onSave, onCancel, onOpen }: {
  rows: TopicRow[]; initialParent: string; onSave: (topic: Topic) => void; onCancel: () => void; onOpen: (id: string) => void
}) {
  const [name, setName] = useState('')
  const [parent, setParent] = useState(initialParent)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<unknown>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!name.trim() || busy) return
    setBusy(true)
    setFailure(null)
    try { onSave(await api<Topic>('/interests/topics', { method: 'POST', body: { name, parent_id: parent || null } })) }
    catch (error) { setFailure(error) }
    finally { setBusy(false) }
  }

  return <div className="panel interest-editor">
    <h2>Новая тема</h2>
    <form onSubmit={submit}>
      <fieldset className="composer interest-fields" disabled={busy}>
        <label htmlFor="new-topic-name">Название темы</label>
        <input id="new-topic-name" value={name} onChange={event => setName(event.target.value)} maxLength={MAX_NAME} required />
        <ParentSelect id="new-topic-parent" rows={rows} value={parent} onChange={setParent} />
        <div className="interest-actions">
          <button type="submit" className="button primary" disabled={!name.trim()}>Добавить тему</button>
          <button type="button" className="button" onClick={onCancel}>Отмена</button>
        </div>
      </fieldset>
    </form>
    <SaveError failure={failure} onOpen={onOpen} />
  </div>
}

function preferenceDraft(topic: Topic) {
  return {
    status: topic.preference?.status ?? 'unexplored' as InterestStatus,
    motives: topic.preference?.motives.join('\n') ?? '',
    note: topic.preference?.note ?? '',
  }
}

export function TopicEditor({ topic, rows, onSave, onDelete, onAddChild, onOpen, reload }: {
  topic: Topic; rows: TopicRow[]; onSave: (topic: Topic) => void; onDelete: (id: string) => void;
  onAddChild: (id: string) => void; onOpen: (id: string) => void; reload: () => Promise<Topic[] | undefined>
}) {
  const [name, setName] = useState(topic.name)
  const [parent, setParent] = useState(topic.parent_id ?? '')
  const [preference, setPreference] = useState(() => preferenceDraft(topic))
  const [version, setVersion] = useState(topic.version)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<unknown>(null)
  const [savedMessage, setSavedMessage] = useState('')
  const [latest, setLatest] = useState<Topic>()
  const base = `/interests/${topic.id}`
  const structure = `/interests/topics/${topic.id}`
  const conflict = failure instanceof ApiError && failure.code === 'interest_version_conflict'
  const hasChildren = rows.some(row => row.topic.parent_id === topic.id)
  const parentName = rows.find(row => row.topic.id === topic.parent_id)?.topic.name

  async function perform(action: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setFailure(null)
    setLatest(undefined)
    setSavedMessage('')
    try { await action() }
    catch (error) { setFailure(error) }
    finally { setBusy(false) }
  }

  function apply(saved: Topic, section: 'preference' | 'structure', message: string) {
    setVersion(saved.version)
    if (section === 'preference') setPreference(preferenceDraft(saved))
    else {
      setName(saved.name)
      setParent(saved.parent_id ?? '')
    }
    setSavedMessage(message)
    onSave(saved)
  }

  function savePreference(event: FormEvent) {
    event.preventDefault()
    const motives = preference.motives.split('\n').map(line => line.trim()).filter(Boolean)
    if (motives.length > 10 || motives.some(motive => Array.from(motive).length > MAX_NAME)) {
      setSavedMessage('')
      setFailure(new ApiError('Можно указать до 10 мотивов по 120 символов каждый.', 422))
      return
    }
    void perform(async () => {
      const saved = await api<Topic>(`${base}/preference`, {
        method: 'PUT', body: { version, status: preference.status, motives, note: preference.note },
      })
      apply(saved, 'preference', 'Отношение сохранено.')
    })
  }

  function saveStructure(event: FormEvent) {
    event.preventDefault()
    if (!name.trim()) return
    void perform(async () => {
      const saved = await api<Topic>(structure, { method: 'PATCH', body: { version, name, parent_id: parent || null } })
      apply(saved, 'structure', 'Тема сохранена.')
    })
  }

  function reset() {
    if (!window.confirm('Сбросить текущую оценку? Прежние значения останутся в истории.')) return
    void perform(async () => {
      const saved = await api<Topic>(`${base}/preference?version=${version}`, { method: 'DELETE' })
      apply(saved, 'preference', 'Оценка сброшена. История сохранена.')
    })
  }

  function remove() {
    if (!window.confirm('Удалить эту личную тему, её оценку, заметку и историю?')) return
    void perform(async () => {
      await api<void>(`${structure}?version=${version}`, { method: 'DELETE' })
      onDelete(topic.id)
    })
  }

  async function readLatest() {
    const current = (await reload())?.find(entry => entry.id === topic.id)
    if (current) setLatest(current)
  }

  function resolveConflict(keepDraft: boolean) {
    if (!latest) return
    setVersion(latest.version)
    if (!keepDraft) {
      setPreference(preferenceDraft(latest))
      setName(latest.name)
      setParent(latest.parent_id ?? '')
    }
    setLatest(undefined)
    setFailure(null)
  }

  return <div className="panel interest-editor">
    <div className="panel-heading">
      <div><h2>{topic.name}</h2><p className="help">{topic.source === 'catalog' ? 'Тема каталога' : 'Личная тема'}{parentName ? ` · ${parentName}` : ''}</p></div>
      <button className="button compact" type="button" onClick={() => onAddChild(topic.id)}>Добавить поднаправление</button>
    </div>
    <form onSubmit={savePreference}>
      <fieldset className="composer interest-fields" disabled={busy || conflict}>
        <label htmlFor="interest-status">Отношение к теме</label>
        <select id="interest-status" value={preference.status} onChange={event => setPreference({ ...preference, status: event.target.value as InterestStatus })}>
          {Object.entries(statusLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
        </select>
        <label htmlFor="interest-motives">Мотивы</label>
        <textarea id="interest-motives" value={preference.motives} rows={3} maxLength={1210} aria-describedby="motives-help"
          onChange={event => setPreference({ ...preference, motives: event.target.value })} />
        <p id="motives-help" className="help">Один мотив на строку. Например, любопытство или критическое изучение.</p>
        <label htmlFor="interest-note">Заметка</label>
        <textarea id="interest-note" value={preference.note} rows={3} maxLength={2000}
          onChange={event => setPreference({ ...preference, note: event.target.value })} />
        <div className="interest-actions">
          <button type="submit" className="button primary">Сохранить отношение</button>
          {topic.preference && <button className="button" type="button" onClick={reset}>Сбросить оценку</button>}
        </div>
      </fieldset>
    </form>
    {topic.source === 'personal' && <details className="interest-details">
      <summary>Редактирование темы</summary>
      <form className="interest-structure" onSubmit={saveStructure}>
        <fieldset className="composer interest-fields" disabled={busy || conflict}>
          <label htmlFor="edit-topic-name">Название темы</label>
          <input id="edit-topic-name" value={name} onChange={event => setName(event.target.value)} maxLength={MAX_NAME} required />
          <ParentSelect id="edit-topic-parent" rows={allowedParents(rows, topic.id)} value={parent} onChange={setParent} />
          <div className="interest-actions">
            <button type="submit" className="button" disabled={!name.trim()}>Сохранить тему</button>
            <button type="button" className="button danger" disabled={hasChildren} onClick={remove}>Удалить личную тему</button>
          </div>
          {hasChildren && <p className="help">Перед удалением перенесите или удалите дочерние темы.</p>}
        </fieldset>
      </form>
    </details>}
    {busy && <p role="status" className="muted">Сохраняем изменения…</p>}
    {savedMessage && <p role="status" className="interest-saved">{savedMessage}</p>}
    <SaveError failure={failure} onOpen={onOpen} />
    {conflict && !latest && <button className="button" type="button" onClick={readLatest}>Загрузить актуальную версию</button>}
    {latest && <div className="notice interest-conflict">
      <strong>Актуальная версия</strong>
      <p>{latest.name} · {statusLabels[latest.preference?.status ?? 'unexplored']}</p>
      <p>Родитель: {rows.find(row => row.topic.id === latest.parent_id)?.topic.name ?? 'нет'}</p>
      {latest.preference?.motives.length ? <p>Мотивы: {latest.preference.motives.join(', ')}</p> : null}
      {latest.preference?.note && <p className="interest-note">{latest.preference.note}</p>}
      <div className="interest-actions">
        <button type="button" className="button compact" onClick={() => resolveConflict(true)}>Оставить мой черновик</button>
        <button type="button" className="button compact" onClick={() => resolveConflict(false)}>Использовать актуальные данные</button>
      </div>
    </div>}
    <TopicHistory topicId={topic.id} version={topic.version} />
  </div>
}
