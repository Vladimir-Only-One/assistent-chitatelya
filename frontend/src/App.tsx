import { useEffect, useState } from 'react'
import { api, type Readiness } from './api'
import { Chat } from './Chat'
import { Jobs } from './Jobs'
import { Interests } from './interests/Interests'
import { Portrait } from './portrait/Portrait'
import { Interviews } from './interview/Interviews'
import { Library, type LibrarySource } from './library/Library'
import { Reflections } from './discussion/Discussion'
import { KnowledgeMap } from './knowledge/KnowledgeMap'
import type { KnowledgeSource } from './knowledge/types'
import { BookConnections } from './bookConnections/BookConnections'
import { ExternalSources } from './external/ExternalSources'

type Tab = 'chat' | 'jobs' | 'interests' | 'portrait' | 'interview' | 'library' | 'reflections' | 'knowledge' | 'connections' | 'external'

export function App() {
  const [tab, setTab] = useState<Tab>('chat')
  const [source, setSource] = useState<LibrarySource>()
  const [reflectionId, setReflectionId] = useState<string>()
  const [interviewId, setInterviewId] = useState<string>()
  const [interviewReflectionId, setInterviewReflectionId] = useState<string>()
  const [status, setStatus] = useState<Readiness | null>()

  function openKnowledgeSource(src: KnowledgeSource) {
    if (src.source_type === 'book_fragment' && src.book_id) {
      setSource({ book: src.book_id, section: src.section_id ?? undefined, offset: src.offset_char ?? undefined }); setTab('library')
    } else if (src.source_type === 'reading_reflection' && src.record_id) {
      setReflectionId(src.record_id); setTab('reflections')
    } else if (src.source_type === 'conversation_reflection' && src.session_id) {
      setInterviewId(src.session_id); setInterviewReflectionId(src.record_id ?? undefined); setTab('interview')
    }
  }

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function check() {
      try {
        const result = await api<Readiness>('/ready', { acceptUnavailable: true })
        if (active) setStatus(result)
      } catch {
        if (active) setStatus(null)
      }
      if (active) timer = setTimeout(check, 3500)
    }
    void check()
    return () => { active = false; clearTimeout(timer) }
  }, [])

  return (
    <div className="app-shell">
      <header className="app-header">
        <h1>Ассистент читателя</h1>
        <span className="local-label">Локальная проверка</span>
      </header>
      <main>
        <section className="system-status" aria-label="Состояние системы" aria-live="polite">
          {status === undefined && <span>Проверяем состояние системы…</span>}
          {status === null && <span className="status bad"><i />Сервер недоступен</span>}
          {status && <>
            <Status ok label="Сервер" value="доступен" />
            <Status ok={status.ready} label="База данных" value={status.ready ? 'готова' : status.database ? 'нужна миграция' : 'недоступна'} />
            <Status ok={status.worker} label="Обработчик" value={status.worker ? 'работает' : 'недоступен'} />
            <Status ok={status.llm_configured} label="OpenAI" value={status.llm_configured ? 'настроен' : 'не настроен'} />
          </>}
        </section>
        <nav className="tabs" aria-label="Разделы">
          <button aria-pressed={tab === 'interests'} onClick={() => setTab('interests')}>Карта интересов</button>
          <button aria-pressed={tab === 'portrait'} onClick={() => setTab('portrait')}>Мой портрет</button>
          <button aria-pressed={tab === 'interview'} onClick={() => { setInterviewId(undefined); setInterviewReflectionId(undefined); setTab('interview') }}>Интервью</button>
          <button aria-pressed={tab === 'library'} onClick={() => { setSource(undefined); setTab('library') }}>Библиотека</button>
          <button aria-pressed={tab === 'reflections'} onClick={() => { setReflectionId(undefined); setTab('reflections') }}>Вопросы и размышления</button>
          <button aria-pressed={tab === 'knowledge'} onClick={() => setTab('knowledge')}>Карта знаний</button>
          <button aria-pressed={tab === 'connections'} onClick={() => setTab('connections')}>Связи книг</button>
          <button aria-pressed={tab === 'external'} onClick={() => setTab('external')}>Внешние источники</button>
          <button aria-pressed={tab === 'chat'} onClick={() => setTab('chat')}>Тестовый диалог</button>
          <button aria-pressed={tab === 'jobs'} onClick={() => setTab('jobs')}>Фоновые задания</button>
        </nav>
        {tab === 'interests' && <Interests />}
        {tab === 'portrait' && <Portrait />}
        {tab === 'interview' && <Interviews initialSession={interviewId} initialReflection={interviewReflectionId} />}
        {tab === 'library' && <Library source={source} />}
        {tab === 'reflections' && <Reflections initialId={reflectionId} openSource={(book, essay) => { setSource({ book, essay }); setTab('library') }} />}
        {tab === 'knowledge' && <KnowledgeMap openSource={openKnowledgeSource} />}
        {tab === 'connections' && <BookConnections openSource={(book, section, offset) => {
          setSource({ book, section, offset }); setTab('library')
        }} />}
        {tab === 'external' && <ExternalSources />}
        {tab === 'chat' && <Chat llmConfigured={status?.llm_configured} />}
        {tab === 'jobs' && <Jobs workerAvailable={status?.worker} />}
      </main>
    </div>
  )
}

function Status({ ok, label, value }: { ok: boolean; label: string; value: string }) {
  return <span className={`status ${ok ? 'good' : 'bad'}`}><i />{label} <strong>{value}</strong></span>
}
