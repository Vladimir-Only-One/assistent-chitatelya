import { type FormEvent, useEffect, useRef, useState } from 'react'

import { api, ApiError, type Dialog, type History, errorText } from '../api'
import type { Topic } from '../interests/types'
import { PortraitValues, SourceValue } from './PortraitHistory'
import { actualityLabels, type Fields, type Item, kindLabels, originLabels, shortText, type Source } from './types'

type DraftSource = { key: number } & (
  { kind: 'manual'; text: string; date: string }
  | { kind: 'message'; messageId: string; excerpt: string }
  | { kind: 'existing'; source: Source }
)

function initialFields(item?: Item): Fields {
  return {
    kind: item?.kind ?? 'belief', content: item?.content ?? '', origin: item?.origin ?? 'direct_statement',
    actuality: item?.actuality ?? 'current', arguments: item?.arguments ?? null, conditions: item?.conditions ?? null,
    valid_from: item?.valid_from ?? null, valid_until: item?.valid_until ?? null, topic_id: item?.topic_id ?? null,
  }
}

export function PortraitForm({ item, onSaved, onCancel }: { item?: Item; onSaved: (item: Item) => void; onCancel: () => void }) {
  const [values, setValues] = useState(() => initialFields(item))
  const [sources, setSources] = useState<DraftSource[]>(() => (item?.sources ?? []).map((source, key) => ({ kind: 'existing', source, key })))
  const [topics, setTopics] = useState<Topic[]>()
  const [topicsError, setTopicsError] = useState('')
  const [picker, setPicker] = useState(false)
  const [busy, setBusy] = useState(false)
  const [reason, setReason] = useState('')
  const [version, setVersion] = useState(item?.version)
  const [failure, setFailure] = useState<unknown>(null)
  const [latest, setLatest] = useState<Item>()
  const next = useRef(sources.length)
  const conflict = failure instanceof ApiError && failure.code === 'portrait_version_conflict'

  async function loadTopics() {
    setTopicsError('')
    try { setTopics(await api<Topic[]>('/interests')) }
    catch (error) { setTopicsError(errorText(error)) }
  }

  useEffect(() => { void loadTopics() }, [])

  function setField<K extends keyof Fields>(name: K, value: Fields[K]) {
    setValues(current => ({ ...current, [name]: value }))
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy || conflict || !values.content.trim()) return
    setBusy(true)
    setFailure(null)
    try {
      const inputs = sources.map(source => source.kind === 'manual' ? { kind: 'manual', text: source.text, occurred_on: source.date || null }
        : source.kind === 'message' ? { kind: 'message', message_id: source.messageId } : { kind: 'existing', source_id: source.source.id })
      const body = { ...values, sources: inputs, reason, ...(item ? { version } : {}) }
      const saved = await api<Item>(item ? `/portrait/${item.id}` : '/portrait', { method: item ? 'PATCH' : 'POST', body })
      onSaved(saved)
    } catch (error) { setFailure(error) }
    finally { setBusy(false) }
  }

  async function readLatest() {
    if (!item) return
    try { setLatest(await api<Item>(`/portrait/${item.id}`)) }
    catch (error) { setFailure(error) }
  }

  function resolveConflict(keep: boolean) {
    if (!latest) return
    setVersion(latest.version)
    if (!keep) {
      setValues(initialFields(latest))
      setSources(latest.sources.map(source => ({ kind: 'existing', source, key: next.current++ })))
      setReason('')
    } else {
      // Another edit may have replaced a source previously referenced by ID.
      const retained = new Set(latest.sources.map(source => source.id))
      setSources(rows => rows.flatMap(source => {
        if (source.kind !== 'existing' || retained.has(source.source.id)) return [source]
        const base = source.source
        if (base.kind === 'manual' && base.text) return [{ kind: 'manual', key: source.key, text: base.text, date: base.occurred_on }]
        if (base.message_id) return [{ kind: 'message', key: source.key, messageId: base.message_id, excerpt: base.excerpt ?? '' }]
        return []
      }))
    }
    setLatest(undefined)
    setFailure(null)
  }

  return <section className="panel portrait-panel" aria-labelledby="portrait-form-title">
    <h2 id="portrait-form-title">{item ? 'Редактирование элемента' : 'Новый элемент портрета'}</h2>
    <form onSubmit={submit}>
      <fieldset className="composer portrait-fields" disabled={busy || conflict}>
        <div className="portrait-form-grid">
          <label>Тип<select aria-label="Тип" value={values.kind} onChange={event => setField('kind', event.target.value as Fields['kind'])}>
            {Object.entries(kindLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Происхождение<select aria-label="Происхождение" value={values.origin} onChange={event => setField('origin', event.target.value as Fields['origin'])}>
            {Object.entries(originLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
        </div>
        <label htmlFor="portrait-content">Содержание</label>
        <textarea id="portrait-content" rows={3} value={values.content} maxLength={1200} required onChange={event => setField('content', event.target.value)} />
        <label htmlFor="portrait-arguments">Аргументы</label>
        <textarea id="portrait-arguments" rows={2} value={values.arguments ?? ''} maxLength={500} onChange={event => setField('arguments', event.target.value || null)} />
        <label htmlFor="portrait-conditions">Условия и исключения</label>
        <textarea id="portrait-conditions" rows={2} value={values.conditions ?? ''} maxLength={500} onChange={event => setField('conditions', event.target.value || null)} />
        <div className="portrait-form-grid">
          <label>Актуальность<select aria-label="Актуальность" value={values.actuality} onChange={event => setField('actuality', event.target.value as Fields['actuality'])}>
            {Object.entries(actualityLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Тема карты интересов<select aria-label="Тема карты интересов" value={values.topic_id ?? ''} disabled={!topics} onChange={event => setField('topic_id', event.target.value || null)}>
            <option value="">Без темы</option>
            {topics?.map(topic => <option value={topic.id} key={topic.id}>{topic.name}</option>)}
          </select></label>
        </div>
        {topicsError && <p className="notice error" role="alert">{topicsError} <button type="button" className="text-button" onClick={loadTopics}>Повторить загрузку тем</button></p>}
        <div className="portrait-form-grid">
          <label>Актуально с<input type="date" value={values.valid_from ?? ''} onChange={event => setField('valid_from', event.target.value || null)} /></label>
          <label>Актуально по<input type="date" value={values.valid_until ?? ''} min={values.valid_from ?? undefined} onChange={event => setField('valid_until', event.target.value || null)} /></label>
        </div>
        <section className="portrait-form-sources" aria-label="Основания элемента">
          <h3>Основания</h3>
          {values.origin !== 'direct_statement' && <p className="help">Для наблюдения или гипотезы добавьте хотя бы одно доступное основание.</p>}
          {sources.map((source, index) => <div className="portrait-source" key={source.key}>
            {source.kind === 'manual' ? <>
              <label>Текст основания {index + 1}<textarea rows={2} required maxLength={400} value={source.text}
                onChange={event => setSources(rows => rows.map(row => row.kind === 'manual' && row.key === source.key ? { ...row, text: event.target.value } : row))} /></label>
              <label>Дата основания {index + 1}<input type="date" value={source.date}
                onChange={event => setSources(rows => rows.map(row => row.kind === 'manual' && row.key === source.key ? { ...row, date: event.target.value } : row))} /></label>
            </> : source.kind === 'message' ? <p>{source.excerpt}</p> : <SourceValue source={source.source} />}
            <button type="button" className="button compact" onClick={() => setSources(rows => rows.filter(row => row.key !== source.key))}>Убрать основание {index + 1}</button>
          </div>)}
          {sources.length < 3 && <div className="interest-actions">
            <button type="button" className="button compact" onClick={() => setSources(rows => [...rows, { kind: 'manual', key: next.current++, text: '', date: '' }])}>Добавить ручную заметку</button>
            <button type="button" className="button compact" aria-expanded={picker} onClick={() => setPicker(current => !current)}>Выбрать реплику из диалога</button>
          </div>}
          {picker && sources.length < 3 && <MessagePicker onSelect={(messageId, excerpt) => {
            setSources(rows => [...rows, { kind: 'message', key: next.current++, messageId, excerpt }])
            setPicker(false)
          }} />}
        </section>
        <label htmlFor="portrait-reason">Причина {item ? 'изменения' : 'добавления'}</label>
        <input id="portrait-reason" value={reason} maxLength={240} onChange={event => setReason(event.target.value)} />
        <div className="interest-actions">
          <button type="submit" className="button primary">{busy ? 'Сохраняем…' : 'Сохранить элемент'}</button>
          <button type="button" className="button" onClick={onCancel}>Отмена</button>
        </div>
      </fieldset>
    </form>
    {failure !== null && <p className="notice error" role="alert">{errorText(failure)}</p>}
    {conflict && !latest && <button type="button" className="button" onClick={readLatest}>Загрузить актуальную версию</button>}
    {latest && <div className="notice portrait-latest">
      <strong>Актуальная версия {latest.version}</strong>
      <PortraitValues value={latest} topics={topics ?? []} />
      {latest.sources.map(source => <SourceValue key={source.id} source={source} />)}
      <div className="interest-actions">
        <button type="button" className="button compact" onClick={() => resolveConflict(true)}>Оставить мой черновик</button>
        <button type="button" className="button compact" onClick={() => resolveConflict(false)}>Использовать актуальные данные</button>
      </div>
    </div>}
  </section>
}

function MessagePicker({ onSelect }: { onSelect: (id: string, excerpt: string) => void }) {
  const [dialogs, setDialogs] = useState<Dialog[]>()
  const [dialogId, setDialogId] = useState('')
  const [messages, setMessages] = useState<History['messages']>()
  const [failure, setFailure] = useState('')
  const [request, setRequest] = useState(0)
  useEffect(() => {
    let active = true
    setFailure('')
    if (!dialogId) {
      api<Dialog[]>('/dialogs').then(entries => { if (active) setDialogs(entries) }).catch(error => { if (active) setFailure(errorText(error)) })
    } else {
      setMessages(undefined)
      api<History>(`/dialogs/${dialogId}/messages`).then(history => { if (active) setMessages(history.messages) })
        .catch(error => { if (active) setFailure(errorText(error)) })
    }
    return () => { active = false }
  }, [dialogId, request])

  return <div className="portrait-source">
    <label>Диалог-источник<select aria-label="Диалог-источник" value={dialogId} onChange={event => { setMessages(undefined); setDialogId(event.target.value) }}>
      <option value="">Выберите диалог</option>
      {dialogs?.map(dialog => <option key={dialog.id} value={dialog.id}>{dialog.title}</option>)}
    </select></label>
    {failure && <p className="notice error" role="alert">{failure} <button type="button" className="text-button" onClick={() => setRequest(value => value + 1)}>Повторить загрузку</button></p>}
    {!failure && (!dialogs || (dialogId && !messages)) && <p className="help" role="status">Загружаем источники…</p>}
    {dialogs?.length === 0 && <p className="help">Сохранённых диалогов пока нет.</p>}
    {dialogId && messages?.length === 0 && <p className="help">В диалоге пока нет реплик.</p>}
    {dialogId && messages?.map(message => <button key={message.id} type="button" className="dialog-link" onClick={() => onSelect(message.id, message.content.slice(0, 400))}>
      {message.role === 'user' ? 'Пользователь' : 'Ассистент'}: {shortText(message.content)}
    </button>)}
  </div>
}
