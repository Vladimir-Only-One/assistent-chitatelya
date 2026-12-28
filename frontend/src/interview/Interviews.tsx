import { useEffect, useRef, useState } from 'react'
import { api, apiFetch, ApiError, dateTime, errorLabels, errorText } from '../api'
import { Candidates } from './Candidates'
import { ConversationTools } from './ConversationTools'
import { SpeakButton, VoicePanel } from '../voice/VoicePanel'
import { useVoice } from '../voice/useVoice'
import { modeLabels, scenarioLabels, sessionPath, type ConversationView, type InterviewSettings, type Mode, type Scenario, type Session } from './types'
import './interview.css'

const descriptions: Record<Mode, string> = {
  interview: 'История сохраняется. Карту интересов учитываем в беседе, предложения в портрет отправляем на вашу проверку.',
  free: 'История сохраняется. Вы выбираете сценарий и можете проверить предложения в портрет.',
  private: 'История живёт в памяти сервера до завершения, перезапуска или 30 минут бездействия. Карта интересов и портрет не используются.',
}
const privatePageNotice = 'reader-private-beseda-ended'
const scenarioDescriptions: Record<Scenario, string> = {
  general: 'Свободный разговор по вашей инициативе.',
  inquiry: 'Уточнение вопроса, предпосылок и способов проверки.',
  argument: 'Уточнение тезиса, оснований и возможных возражений.',
  debate: 'Сравнение позиций и границ их применимости.',
}

export function Interviews({ initialSession, initialReflection }: { initialSession?: string; initialReflection?: string }) {
  const [mode, setMode] = useState<Mode>('interview')
  const [usePortrait, setUsePortrait] = useState(true)
  const [acknowledged, setAcknowledged] = useState(false)
  const [goal, setGoal] = useState('')
  const [scenario, setScenario] = useState<Scenario>('general')
  const [rows, setRows] = useState<Session[]>([])
  const [settings, setSettings] = useState<InterviewSettings>()
  const [view, setView] = useState<ConversationView>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const creation = useRef<{ signature: string; key: string }>(undefined)
  const privateId = view?.session.mode === 'private' ? view.session.id : undefined

  useEffect(() => {
    if (!initialSession) return
    let active = true
    api<ConversationView>(`/interviews/${initialSession}`).then(value => { if (active) setView(value) })
      .catch(problem => { if (active) setError(errorText(problem)) })
    return () => { active = false }
  }, [initialSession])

  useEffect(() => {
    let active = true
    function showPageNotice() {
      try {
        if (sessionStorage.getItem(privatePageNotice)) {
          sessionStorage.removeItem(privatePageNotice)
          setView(undefined)
          setNotice('Приватная беседа завершена при закрытии страницы. Начните новую беседу.')
        }
      } catch { /* The browser may disable access to session storage. */ }
    }
    showPageNotice()
    window.addEventListener('pageshow', showPageNotice)
    Promise.all([api<Session[]>('/interviews'), api<InterviewSettings>('/interviews/settings')]).then(([sessions, config]) => {
      if (active) { setRows(sessions); setSettings(config) }
    }).catch(problem => { if (active) setError(errorText(problem)) })
    return () => { active = false; window.removeEventListener('pageshow', showPageNotice) }
  }, [])

  useEffect(() => {
    if (!privateId) return
    function clear() {
      void apiFetch(`/api/interviews/${privateId}?private_session=true`, { method: 'DELETE', keepalive: true }).catch(() => undefined)
    }
    function onPageHide() {
      try { sessionStorage.setItem(privatePageNotice, '1') } catch { /* No private text or identifier is stored. */ }
      clear()
    }
    window.addEventListener('pagehide', onPageHide)
    return () => { window.removeEventListener('pagehide', onPageHide); clear() }
  }, [privateId])

  function show(next: ConversationView) {
    setView(next)
    if (next.session.mode !== 'private') setRows(current =>
      [next.session, ...current.filter(row => row.id !== next.session.id)]
        .sort((left, right) => right.updated_at.localeCompare(left.updated_at)))
  }

  async function select(action: () => Promise<ConversationView>) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (view?.session.mode === 'private') {
        await api<void>(sessionPath(view.session), { method: 'DELETE' }).catch(problem => {
          if (!(problem instanceof ApiError && problem.code === 'interview_session_gone')) throw problem
        })
        setView(undefined)
        setNotice('Приватная беседа завершена.')
      }
      show(await action())
    } catch (problem) { setError(errorText(problem)) }
    finally { setBusy(false) }
  }

  async function remove(session: Session) {
    await api<void>(sessionPath(session), { method: 'DELETE' })
    if (session.mode === 'private') setNotice('Приватная беседа завершена.')
    else {
      setRows(current => current.filter(row => row.id !== session.id))
      setNotice('Беседа удалена.')
    }
    setView(undefined)
  }

  return <section className="interviews">
    <h2>Интервью</h2>
    {settings?.provider === 'fixture' && <p>Локальный тестовый собеседник. Запросы к OpenAI отключены.</p>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <div className="interview-layout">
      <aside>
        <form className="interview-form" onSubmit={event => {
          event.preventDefault()
          const values = { mode, goal, use_portrait: usePortrait, acknowledged,
            ...(mode !== 'interview' && scenario !== 'general' ? { scenario } : {}) }
          const signature = JSON.stringify(values)
          if (creation.current?.signature !== signature) creation.current = { signature, key: crypto.randomUUID() }
          const key = creation.current.key
          void select(async () => {
            const result = await api<ConversationView>('/interviews', { method: 'POST', body: { ...values, request_key: key } })
            creation.current = undefined
            return result
          })
        }}>
          <label htmlFor="interview-mode">Режим</label>
          <select id="interview-mode" value={mode} onChange={event => {
            const next = event.target.value as Mode
            setMode(next)
            setUsePortrait(next === 'interview')
            setScenario('general')
            setAcknowledged(false)
          }}>
            {Object.entries(modeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <p>{descriptions[mode]}</p>
          {mode !== 'interview' && <p>Свободные и приватные беседы используют локальный тестовый адаптер.</p>}
          {mode !== 'interview' && <>
            <label>Сценарий<select value={scenario} onChange={event => {
              setScenario(event.target.value as Scenario); setAcknowledged(false)
            }}>{Object.entries(scenarioLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
            <p>{scenarioDescriptions[scenario]}</p>
          </>}
          {mode !== 'private' && <label><input type="checkbox" checked={usePortrait} onChange={event => {
            setUsePortrait(event.target.checked)
            setAcknowledged(false)
          }} /> Использовать подходящие элементы портрета</label>}
          <label>Цель разговора{scenario === 'general' ? ' (необязательно)' : ''}<input value={goal} maxLength={300}
            required={mode !== 'interview' && scenario !== 'general'} onChange={event => { setGoal(event.target.value); setAcknowledged(false) }} /></label>
          {mode === 'interview' && <p>При подключении OpenAI текст и разрешённый контекст передаются провайдеру. Удаление в приложении не удаляет возможные копии у провайдера. Для проверки используйте вымышленные данные.</p>}
          <label><input type="checkbox" required checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} /> Я ознакомился с условиями режима</label>
          <button type="submit" disabled={busy || !settings || !acknowledged}>Начать беседу</button>
        </form>
        <h3>Сохранённые беседы</h3>
        {rows.length ? <ul className="interview-sessions">{rows.map(row => <li key={row.id}>
          <button type="button" disabled={busy || view?.session.id === row.id} onClick={() => void select(() => api(sessionPath(row)))}>
            {row.mode === 'free' ? scenarioLabels[row.scenario ?? 'general'] : modeLabels[row.mode]}
            {row.goal ? ` · ${row.goal}` : ''} · {dateTime.format(new Date(row.updated_at))}
          </button>
        </li>)}</ul> : <p>Сохранённых бесед пока нет.</p>}
      </aside>
      {view && settings && <Conversation key={view.session.id} view={view} settings={settings} show={show} remove={remove}
        initialReflection={view.session.id === initialSession ? initialReflection : undefined}
        onGone={() => { setView(undefined); setNotice('Приватная беседа завершена. Начните новую беседу.') }} />}
    </div>
  </section>
}

export function Conversation({ view, settings, show, remove, onGone, discussion = false, initialReflection }: {
  view: ConversationView; settings: InterviewSettings; show: (value: ConversationView) => void
  remove: (session: Session) => Promise<void>; onGone: () => void; discussion?: boolean; initialReflection?: string
}) {
  const { session, messages, operations } = view
  const isDiscussion = discussion || !!session.is_discussion
  const [draft, setDraft] = useState('')
  const voice = useVoice(session.id, session.mode === 'private', text =>
    setDraft(current => current.trim() ? current + '\n' + text : text))
  const [error, setError] = useState('')
  const [topicNotice, setTopicNotice] = useState('')
  const [sending, setSending] = useState(false)
  const [mutating, setMutating] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [failedId, setFailedId] = useState<string>()
  const submission = useRef<{ key: string; content?: string; retry?: string }>(undefined)
  const mounted = useRef(true)
  const cancelled = useRef(false)
  const last = operations.at(-1)
  const failure = failedId ?? (last?.status === 'failed' ? last.id : undefined)
  const failedOperation = operations.find(operation => operation.id === failure)
  const canRetry = !!failure && (!failedOperation ||
    operations.filter(operation => operation.message_id === failedOperation.message_id).length < settings.max_attempts)
  const pending = last?.status === 'pending'
  const ready = !sending && !mutating && !pending && session.status === 'active' && !session.pending_permission

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false; cancelled.current = true }
  }, [])

  function problem(reason: unknown) {
    if (session.mode === 'private' && reason instanceof ApiError && reason.code === 'interview_session_gone') onGone()
    else setError(errorText(reason))
  }

  useEffect(() => {
    if (!pending) return
    const timer = setTimeout(() => {
      api<ConversationView>(sessionPath(session)).then(value => {
        if (mounted.current && !cancelled.current) {
          show(value)
          if (value.operations.at(-1)?.status === 'succeeded') {
            const original = value.messages.find(message => message.id === last.message_id)?.content
            setDraft(current => current.trim() === original ? '' : current)
          }
        }
      }).catch(reason => { if (mounted.current) problem(reason) })
    }, 1100)
    return () => clearTimeout(timer)
  })

  async function send(retry?: string) {
    const content = retry ? undefined : draft.trim()
    if (!ready || (!retry && !content)) return
    let request = submission.current
    if (!request || request.content !== content || request.retry !== retry) {
      request = { key: crypto.randomUUID(), content, retry }
      submission.current = request
    }
    setSending(true)
    setError('')
    setTopicNotice('')
    cancelled.current = false
    try {
      const next = await api<ConversationView>(sessionPath(session, '/messages'), { method: 'POST',
        body: { request_key: request.key, ...(retry ? { retry_of: retry } : { content }) } })
      if (!mounted.current || cancelled.current) return
      show(next)
      setFailedId(undefined)
      submission.current = undefined
      const status = next.operations.find(operation => operation.request_key === request.key)?.status
      if (status === 'succeeded') {
        const attempted = next.operations.find(operation => operation.request_key === request.key)
        const original = next.messages.find(message => message.id === attempted?.message_id)?.content
        setDraft(current => current.trim() === (content ?? original) ? '' : current)
      }
    } catch (reason) {
      if (!mounted.current || cancelled.current) return
      problem(reason)
      if (reason instanceof ApiError && reason.code && !['interview_paused', 'interview_completed', 'interview_session_gone'].includes(reason.code)) {
        try {
          const next = await api<ConversationView>(sessionPath(session))
          if (mounted.current && !cancelled.current) {
            show(next)
            const operation = next.operations.find(entry => entry.request_key === request.key)
            if (operation?.status === 'failed') setFailedId(operation.id)
          }
        } catch { /* The same request key remains available on retry. */ }
      }
    } finally { if (mounted.current) setSending(false) }
  }

  async function change(suffix: string, action?: 'allow' | 'decline' | 'skip') {
    setMutating(true)
    setError('')
    if (suffix === '/pause' || suffix === '/complete') cancelled.current = true
    try {
      const path = isDiscussion && (suffix === '/complete' || suffix === '/reopen')
        ? `/discussion/sessions/${session.id}${suffix}` : sessionPath(session, suffix)
      show(await api<ConversationView>(path, {
        method: 'POST', ...(action ? { body: { decision: action, version: session.version } } : {}),
      }))
      if (action) setTopicNotice(action === 'allow' ? 'Тема разрешена. Отправьте реплику, чтобы продолжить.' :
        'Тема пропущена. Отправьте реплику о том, что хотите обсудить.')
    } catch (reason) {
      if (suffix === '/pause' || suffix === '/complete') cancelled.current = false
      problem(reason)
    }
    finally { setMutating(false) }
  }

  return <section className="interview-thread">
    <h3>{isDiscussion ? 'Обсуждение эссе' : modeLabels[session.mode]}</h3>
    <p>{session.use_portrait ? 'Используется подходящий контекст из портрета.' : 'Контекст из портрета отключён.'} {session.status === 'paused' && 'Беседа на паузе.'}</p>
    {session.status === 'completed' && <p role="status">{isDiscussion ? 'Обсуждение завершено. История сохранена.' : 'Беседа завершена. История сохранена.'}</p>}
    {session.goal && <p>Цель · {session.goal}</p>}
    <ol className="interview-messages" aria-label="Реплики беседы">
      <li><strong>Собеседник</strong><p>{session.opening}</p><SpeakButton voice={voice} /></li>
      {messages.map(message => <li key={message.id} className={message.role}>
        <strong>{message.role === 'user' ? 'Вы' : 'Собеседник'}</strong><p>{message.content}</p>
        {message.role === 'assistant' && <SpeakButton voice={voice} message={message.id} />}
      </li>)}
    </ol>
    {session.pending_permission && session.status !== 'completed' && <div className="interview-actions">
      <button disabled={mutating} onClick={() => void change('/topic', 'allow')}>Разрешить</button>
      <button disabled={mutating} onClick={() => void change('/topic', 'decline')}>Отказаться от темы</button>
    </div>}
    {topicNotice && <p role="status">{topicNotice}</p>}
    <VoicePanel voice={voice} privateSession={session.mode === 'private'} active={ready} />
    <form className="interview-form" onSubmit={event => { event.preventDefault(); void send() }}>
      {session.status !== 'completed' && <label>Ваша реплика<textarea value={draft} maxLength={settings.max_chars} onChange={event => setDraft(event.target.value)} /></label>}
      <div className="interview-actions">
        {session.status !== 'completed' && <button type="submit" disabled={!ready || !draft.trim() ||
          (!!failedOperation && messages.some(message => message.id === failedOperation.message_id && message.content === draft.trim()))}>Отправить</button>}
        {session.status !== 'completed' && canRetry && <button type="button" disabled={!ready} onClick={() => void send(failure)}>Повторить запрос</button>}
        {session.status !== 'completed' && session.mode === 'interview' && session.current_topic && !session.pending_permission &&
          <button type="button" disabled={!ready} onClick={() => void change('/topic', 'skip')}>Сменить тему</button>}
        {session.mode !== 'private' && session.status !== 'completed' && <button type="button" disabled={mutating}
          onClick={() => void change(session.status === 'paused' ? '/resume' : '/pause')}>
          {session.status === 'paused' ? 'Продолжить' : 'Пауза'}
        </button>}
        {isDiscussion && session.status !== 'completed' && <button type="button" disabled={mutating}
          onClick={() => void change('/complete')}>Завершить обсуждение</button>}
        {isDiscussion && session.status === 'completed' && <button type="button" disabled={mutating}
          onClick={() => void change('/reopen')}>Открыть обсуждение</button>}
        {session.mode === 'free' && <button type="button" disabled={mutating}
          onClick={() => void change(session.status === 'completed' ? '/reopen' : '/complete')}>
          {session.status === 'completed' ? 'Открыть беседу' : 'Завершить беседу'}
        </button>}
        <button type="button" disabled={mutating} onClick={() => setConfirming(true)}>{session.mode === 'private' ? 'Завершить приватную беседу' : 'Удалить беседу'}</button>
      </div>
    </form>
    {(sending || pending) && session.status === 'active' && <p role="status">Ждём ответ собеседника…</p>}
    {error && <p role="alert">{error}</p>}
    {session.status !== 'completed' && !error && last?.status === 'failed' && <p role="alert">{errorLabels[last.error_code ?? ''] ?? 'Реплика осталась в истории. Можно повторить запрос или отправить новую.'}</p>}
    {confirming && <div className="interview-form">
      <p>{session.mode === 'private' ? 'Очистить приватную беседу?' :
        'Удалить историю и кандидатов? Зависимые сведения портрета, эссе, обсуждения и сохранённые записи могут быть удалены.'}</p>
      <div className="interview-actions">
        <button disabled={mutating} onClick={() => {
          cancelled.current = true
          setMutating(true)
          void remove(session).catch(reason => {
            cancelled.current = false
            problem(reason)
          }).finally(() => { if (mounted.current) setMutating(false) })
        }}>Подтвердить</button>
        <button disabled={mutating} onClick={() => setConfirming(false)}>Отмена</button>
      </div>
    </div>}
    {session.mode === 'interview' && <Candidates sessionId={session.id} revision={session.version} />}
    {(session.mode === 'free' || session.mode === 'private') &&
      <ConversationTools view={view} show={show} locked={sending || pending || mutating} initialReflection={initialReflection} />}
    {session.mode === 'free' && ((session.scenario ?? 'general') !== 'general' || view.scenario_events?.some(e => e.scenario !== 'general')) &&
      <Candidates sessionId={session.id} revision={session.version} />}
  </section>
}
