import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError, dateTime, type Dialog, errorLabels, errorText, type History, type Operation } from './api'

export function Chat({ llmConfigured }: { llmConfigured: boolean | undefined }) {
  const [dialogs, setDialogs] = useState<Dialog[]>([])
  const [selected, setSelected] = useState<string>()
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const listVersion = useRef(0)

  const refresh = useCallback(async () => {
    const current = ++listVersion.current
    setError('')
    try {
      const entries = await api<Dialog[]>('/dialogs')
      if (current !== listVersion.current) return
      setDialogs(entries)
      setSelected(id => entries.some(entry => entry.id === id) ? id : entries[0]?.id)
      setLoaded(true)
    } catch (failure) { if (current === listVersion.current) setError(errorText(failure)) }
  }, [])

  useEffect(() => { void refresh() }, [refresh])

  async function create() {
    setBusy(true)
    setError('')
    try {
      const dialog = await api<Dialog>('/dialogs', { method: 'POST', body: {} })
      listVersion.current++
      setDialogs(entries => [dialog, ...entries])
      setSelected(dialog.id)
      setLoaded(true)
    } catch (failure) { setError(errorText(failure)) }
    finally { setBusy(false) }
  }

  const dialog = dialogs.find(entry => entry.id === selected)

  return <section className="workspace chat-workspace" aria-label="Тестовый диалог">
    <aside className="dialog-list">
      <h2>Диалоги</h2>
      <button className="button primary" onClick={create} disabled={busy}>Новый диалог</button>
      {error && <div className="notice error" role="alert">{error} <button className="text-button" onClick={refresh}>Обновить</button></div>}
      {loaded && dialogs.length === 0 && <p className="muted">Диалогов пока нет.</p>}
      {dialogs.map(entry => <button key={entry.id} className="dialog-link" aria-pressed={selected === entry.id} onClick={() => setSelected(entry.id)}>
        <span>{entry.title}</span><small>{dateTime.format(new Date(entry.created_at))}</small>
      </button>)}
    </aside>
    {dialog ? <Conversation key={dialog.id} dialog={dialog} llmConfigured={llmConfigured} onDelete={refresh} /> :
      <div className="panel empty"><h2>Тестовый диалог</h2><p>Создайте диалог и отправьте вымышленное сообщение.</p></div>}
  </section>
}

type Intent = { content: string; retry_of?: never } | { content?: never; retry_of: string }

function Conversation({ dialog, llmConfigured, onDelete }: { dialog: Dialog; llmConfigured: boolean | undefined; onDelete: () => Promise<void> }) {
  const [history, setHistory] = useState<History>()
  const [draft, setDraft] = useState('')
  const [error, setError] = useState('')
  const [sending, setSending] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const request = useRef<{ key: string; intent: string } | null>(null)
  const version = useRef(0)
  const inFlight = useRef(false)
  const path = `/dialogs/${dialog.id}`

  const refresh = useCallback(async () => {
    const current = ++version.current
    try {
      const result = await api<History>(`${path}/messages`)
      if (current === version.current) setHistory(result)
    } catch (failure) {
      if (current === version.current) setError(errorText(failure))
    }
  }, [path])

  const pending = history?.operations.some(operation => operation.status === 'pending') ?? false
  useEffect(() => {
    void refresh()
    return () => { version.current++ }
  }, [refresh])
  useEffect(() => {
    if (!pending) return
    const interval = setInterval(refresh, 2000)
    return () => clearInterval(interval)
  }, [pending, refresh])

  async function dispatch(intent: Intent) {
    if (inFlight.current || pending) return
    inFlight.current = true
    setSending(true)
    setError('')
    const intentKey = JSON.stringify(intent)
    if (request.current?.intent !== intentKey) request.current = { intent: intentKey, key: crypto.randomUUID() }
    try {
      const result = await api<History>(`${path}/messages`, { method: 'POST', body: { ...intent, request_key: request.current.key } })
      version.current++
      setHistory(result)
      if (intent.content) setDraft('')
      request.current = null
    } catch (failure) {
      setError(errorText(failure))
      if (failure instanceof ApiError && failure.operation) {
        request.current = null
        if (intent.content) setDraft('')
      }
      await refresh()
    } finally {
      inFlight.current = false
      setSending(false)
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (draft.trim()) void dispatch({ content: draft.trim() })
  }

  async function remove() {
    if (!window.confirm('Удалить диалог и его историю? Связанные персональные эссе также будут удалены.')) return
    setDeleting(true)
    setError('')
    try {
      await api<void>(path, { method: 'DELETE' })
      await onDelete()
    } catch (failure) { setError(errorText(failure)) }
    finally { setDeleting(false) }
  }

  const messageOperations = new Map<string, Operation[]>()
  for (const operation of history?.operations ?? []) {
    const entries = messageOperations.get(operation.message_id) ?? []
    entries.push(operation)
    messageOperations.set(operation.message_id, entries)
  }

  return <div className="panel conversation">
    <div className="panel-heading">
      <h2>{dialog.title}</h2>
      <button className="button danger" disabled={deleting} onClick={remove}>Удалить диалог</button>
    </div>
    {llmConfigured === false && <p className="notice">Для ответа OpenAI нужно указать ключ и модель в локальных настройках.</p>}
    {!history && !error && <p className="muted" role="status">Загружаем историю…</p>}
    <div className="messages" aria-label="История диалога">
      {history?.messages.length === 0 && <p className="muted">В этом диалоге пока нет сообщений.</p>}
      {history?.messages.map(message => {
        const operations = messageOperations.get(message.id) ?? []
        const latest = operations.at(-1)
        const canRetry = latest?.status === 'failed' && operations.length < history.max_attempts
        return <article className={`message ${message.role}`} key={message.id}>
          <div className="message-heading"><strong>{message.role === 'user' ? 'Вы' : 'OpenAI'}</strong><time dateTime={message.created_at}>{dateTime.format(new Date(message.created_at))}</time></div>
          <p>{message.content}</p>
          {operations.map(operation => <OperationDetails key={operation.id} operation={operation} />)}
          {canRetry && <button className="button compact" disabled={sending || pending || deleting || llmConfigured === false} onClick={() => dispatch({ retry_of: latest.id })}>Повторить запрос</button>}
        </article>
      })}
    </div>
    {error && <p className="notice error" role="alert">{error} <button className="text-button" onClick={refresh}>Обновить историю</button></p>}
    <form className="composer" onSubmit={submit}>
      <label htmlFor="test-message">Тестовое сообщение</label>
      <p className="help" id="chat-help">Используйте только вымышленные данные. Сообщение и часть этого диалога передаются OpenAI.</p>
      <textarea id="test-message" aria-describedby="chat-help" value={draft} onChange={event => setDraft(event.target.value)} maxLength={history?.max_chars ?? 1000} rows={3} placeholder="Например: придумай имя коту-астроному" required />
      <button className="button primary" type="submit" disabled={!draft.trim() || sending || pending || deleting || llmConfigured === false}>
        {sending || pending ? 'Ожидаем ответ…' : 'Отправить в OpenAI'}
      </button>
    </form>
  </div>
}

function OperationDetails({ operation }: { operation: Operation }) {
  const label = operation.status === 'succeeded' ? 'Ответ получен' : operation.status === 'pending' ? 'Ожидаем ответ' : 'Ошибка запроса'
  return <details className="operation">
    <summary>{label}{operation.model ? ` · ${operation.model}` : ''}</summary>
    {operation.error_code && <p className="notice error">{errorLabels[operation.error_code] ?? 'Не удалось получить ответ.'}</p>}
    <dl className="detail-list">
      <dt>Входные токены</dt><dd>{operation.input_tokens ?? 'нет данных'}</dd>
      <dt>Выходные токены</dt><dd>{operation.output_tokens ?? 'нет данных'}</dd>
      <dt>Всего токенов</dt><dd>{operation.total_tokens ?? 'нет данных'}</dd>
      <dt>Длительность</dt><dd>{operation.duration_ms === null ? 'нет данных' : `${operation.duration_ms} мс`}</dd>
      <dt>Идентификатор запроса</dt><dd className="request-id">{operation.correlation_id}</dd>
    </dl>
  </details>
}
