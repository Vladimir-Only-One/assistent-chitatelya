import { useEffect, useRef, useState } from 'react'
import { api, errorText } from '../api'
import { Conversation } from '../interview/Interviews'
import type { ConversationView, InterviewSettings, Session } from '../interview/types'

export type Selection = { essay_id: string; paragraph: number; note_index: number | null }
type Reflection = Selection & { id: string; book_id: string; book_title: string; session_id: string | null
  kind: 'question' | 'reflection'; content: string; status: 'open' | 'closed'; version: number; updated_at: string }

export function DiscussionThread({ initial, onClose, selection }: { initial: ConversationView; onClose: () => void; selection?: Selection }) {
  const [view, setView] = useState(initial)
  const [settings, setSettings] = useState<InterviewSettings>()
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [content, setContent] = useState('')
  const [kind, setKind] = useState<'question' | 'reflection'>('question')
  const [notice, setNotice] = useState('')
  const key = useRef(crypto.randomUUID())
  useEffect(() => { api<InterviewSettings>('/interviews/settings').then(setSettings).catch(e => setError(errorText(e))) }, [])
  async function remove(session: Session) {
    await api<void>(`/interviews/${session.id}`, { method: 'DELETE' })
    onClose()
  }
  return <section aria-label="Диалог обсуждения">
    {error && <p role="alert">{error}</p>}
    {settings && <Conversation view={view} settings={settings} show={setView} remove={remove} onGone={onClose} discussion />}
    {selection && !saving && <button onClick={() => { setSaving(true); setNotice('') }}>Сохранить вопрос или размышление из беседы</button>}
    {selection && saving && <form onSubmit={async e => {
      e.preventDefault(); setError('')
      try {
        await api('/discussion/reflections', { method: 'POST', body: { ...selection, kind, content,
          session_id: view.session.id, request_key: key.current } })
        key.current = crypto.randomUUID(); setContent(''); setSaving(false); setNotice('Запись сохранена.')
      } catch (problem) { setError(errorText(problem)) }
    }}>
      <label>Тип<select value={kind} onChange={e => setKind(e.target.value as 'question' | 'reflection')}>
        <option value="question">Вопрос</option><option value="reflection">Размышление</option>
      </select></label>
      <label>Текст<textarea required maxLength={1200} value={content} onChange={e => setContent(e.target.value)} /></label>
      <div className="library-actions">
        <button disabled={!content.trim()}>Сохранить</button><button type="button" onClick={() => setSaving(false)}>Отмена</button>
      </div>
    </form>}
    {notice && <p role="status">{notice}</p>}
    <button onClick={onClose}>Скрыть обсуждение</button>
  </section>
}

export function SelectionActions({ selection }: { selection: Selection }) {
  const [view, setView] = useState<ConversationView>()
  const [kind, setKind] = useState<'question' | 'reflection'>()
  const [content, setContent] = useState('')
  const [portrait, setPortrait] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const key = useRef(crypto.randomUUID())
  async function run(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  return <div className="discussion-actions">
    {!view && !kind && <>
      <button disabled={busy} onClick={() => void run(async () => {
        const next = await api<ConversationView>('/discussion/sessions', { method: 'POST',
          body: { ...selection, request_key: key.current, use_portrait: portrait } })
        setView(next); key.current = crypto.randomUUID()
      })}>Обсудить</button>
      <button onClick={() => { setKind('question'); setNotice('') }}>Отложить вопрос</button>
      <button onClick={() => { setKind('reflection'); setNotice('') }}>Сохранить размышление</button>
      <label><input type="checkbox" checked={portrait} onChange={e => setPortrait(e.target.checked)} /> Использовать подходящий контекст портрета</label>
    </>}
    {kind && <form className="library-form" onSubmit={e => { e.preventDefault(); void run(async () => {
      await api('/discussion/reflections', { method: 'POST', body: { ...selection, kind, content, request_key: key.current } })
      setKind(undefined); setContent(''); key.current = crypto.randomUUID(); setNotice('Запись сохранена.')
    }) }}>
      <label>{kind === 'question' ? 'Вопрос' : 'Размышление'}<textarea required maxLength={1200} value={content} onChange={e => setContent(e.target.value)} /></label>
      <button disabled={busy || !content.trim()}>Сохранить</button>
      <button type="button" onClick={() => { setKind(undefined); setContent('') }}>Отмена</button>
    </form>}
    {view && <DiscussionThread initial={view} selection={selection} onClose={() => setView(undefined)} />}
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
  </div>
}

export function Reflections({ openSource, initialId }: { openSource: (book: string, essay: string) => void; initialId?: string }) {
  const [rows, setRows] = useState<Reflection[]>([])
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [thread, setThread] = useState<ConversationView>()
  const [threadSelection, setThreadSelection] = useState<Selection>()
  const [editing, setEditing] = useState<Reflection>()
  const [deleting, setDeleting] = useState<string>()
  const [busy, setBusy] = useState(false)
  const keys = useRef(new Map<string, string>())
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (initialId && rows.some(row => row.id === initialId)) document.getElementById(`reflection-${initialId}`)?.scrollIntoView?.()
  }, [initialId, rows])
  useEffect(() => {
    let active = true
    const params = new URLSearchParams({ query, ...(status ? { status } : {}) })
    api<Reflection[]>(`/discussion/reflections?${params}`).then(value => { if (active) setRows(value) })
      .catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [query, status, revision])
  async function run(action: () => Promise<void>) {
    setBusy(true); setError('')
    try { await action(); setRevision(v => v + 1) } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  function reopen(row: Reflection) {
    let key = keys.current.get(row.id)
    if (!key) { key = crypto.randomUUID(); keys.current.set(row.id, key) }
    return run(async () => {
      setThread(await api<ConversationView>(`/discussion/reflections/${row.id}/discussion`, { method: 'POST', body: { request_key: key } }))
      setThreadSelection({ essay_id: row.essay_id, paragraph: row.paragraph, note_index: row.note_index })
      keys.current.delete(row.id)
    })
  }
  return <section><h2>Вопросы и размышления</h2>
    <div className="reflection-filters">
    <label>Поиск<input value={query} onChange={e => setQuery(e.target.value)} /></label>
    <label>Статус<select value={status} onChange={e => setStatus(e.target.value)}>
      <option value="">Все</option><option value="open">Открытые</option><option value="closed">Закрытые</option>
    </select></label>
    </div>
    {error && <p role="alert">{error}</p>}
    {!rows.length && <p>Записей нет.</p>}
    <ul>{rows.map(row => <li key={row.id}><article id={`reflection-${row.id}`} aria-label={row.id === initialId ? 'Выбранная запись' : undefined}>
      <h3>{row.kind === 'question' ? 'Вопрос' : 'Размышление'} · {row.status === 'open' ? 'Открыто' : 'Закрыто'}</h3>
      <p>{row.content}</p><small>{row.book_title} · {new Date(row.updated_at).toLocaleString('ru-RU')}</small>
      <div className="library-actions">
        <button onClick={() => openSource(row.book_id, row.essay_id)}>Открыть источник</button>
        <button disabled={busy} onClick={() => void reopen(row)}>{row.session_id ? 'Продолжить обсуждение' : 'Начать обсуждение'}</button>
        <button onClick={() => setEditing({ ...row })}>Редактировать</button>
        <button disabled={busy} onClick={() => void run(async () => {
          await api(`/discussion/reflections/${row.id}`, { method: 'PATCH', body: { version: row.version, content: row.content,
            status: row.status === 'open' ? 'closed' : 'open' } })
        })}>{row.status === 'open' ? 'Закрыть' : 'Открыть'}</button>
        <button onClick={() => setDeleting(row.id)}>Удалить</button>
      </div>
      {editing?.id === row.id && <form onSubmit={e => { e.preventDefault(); void run(async () => {
        await api(`/discussion/reflections/${row.id}`, { method: 'PATCH', body: {
          version: editing.version, content: editing.content, status: editing.status } }); setEditing(undefined)
      }) }}><label>Текст<textarea required maxLength={1200} value={editing.content} onChange={e => setEditing({ ...editing, content: e.target.value })} /></label>
        <div className="library-actions">
          <button disabled={busy}>Сохранить</button><button type="button" onClick={() => setEditing(undefined)}>Отмена</button>
        </div></form>}
      {deleting === row.id && <p>Удалить запись? Диалог сохранится. <button disabled={busy} onClick={() => void run(async () => {
        await api<void>(`/discussion/reflections/${row.id}`, { method: 'DELETE' }); setDeleting(undefined)
      })}>Подтвердить удаление</button> <button onClick={() => setDeleting(undefined)}>Отмена</button></p>}
    </article></li>)}</ul>
    {thread && <DiscussionThread key={thread.session.id} initial={thread} selection={threadSelection}
      onClose={() => { setThread(undefined); setRevision(v => v + 1) }} />}
  </section>
}
