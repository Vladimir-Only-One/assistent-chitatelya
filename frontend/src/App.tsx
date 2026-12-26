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
import { Recommendations } from './recommendations/Recommendations'
import type { SourceKind } from './recommendations/types'
import { IntellectualHistory } from './history/IntellectualHistory'
import { QualityComparison } from './quality/QualityComparison'
import { EssayQuality } from './quality/EssayQuality'

type Tab = 'chat' | 'jobs' | 'interests' | 'portrait' | 'interview' | 'library' | 'reflections' | 'knowledge' | 'connections' | 'external' | 'recommendations' | 'history' | 'quality' | 'essay-quality'

export function App() {
  const [tab, setTab] = useState<Tab>('chat')
  const [source, setSource] = useState<LibrarySource>()
  const [reflectionId, setReflectionId] = useState<string>()
  const [interviewId, setInterviewId] = useState<string>()
  const [interviewReflectionId, setInterviewReflectionId] = useState<string>()
  const [status, setStatus] = useState<Readiness | null>()
  const [recSource, setRecSource] = useState<{ kind: SourceKind; id: string }>()
  const [historyPortrait, setHistoryPortrait] = useState<string>()

  function openRecommendation(kind: SourceKind, id: string) {
    setRecSource({ kind, id })
    if (kind === 'book') { setSource({ book: id }); setTab('library') }
    else if (kind === 'knowledge' || kind === 'edge') setTab('knowledge')
    else if (kind === 'connection') setTab('connections')
    else if (kind === 'interest') setTab('interests')
    else if (kind === 'portrait') { setHistoryPortrait(undefined); setTab('portrait') }
  }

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
          <button aria-pressed={tab === 'interests'} onClick={() => { setRecSource(undefined); setTab('interests') }}>Карта интересов</button>
          <button aria-pressed={tab === 'portrait'} onClick={() => { setHistoryPortrait(undefined); setRecSource(undefined); setTab('portrait') }}>Мой портрет</button>
          <button aria-pressed={tab === 'interview'} onClick={() => { setInterviewId(undefined); setInterviewReflectionId(undefined); setTab('interview') }}>Интервью</button>
          <button aria-pressed={tab === 'library'} onClick={() => { setSource(undefined); setTab('library') }}>Библиотека</button>
          <button aria-pressed={tab === 'reflections'} onClick={() => { setReflectionId(undefined); setTab('reflections') }}>Вопросы и размышления</button>
          <button aria-pressed={tab === 'history'} onClick={() => setTab('history')}>Интеллектуальная история</button>
          <button aria-pressed={tab === 'quality'} onClick={() => setTab('quality')}>Оценка пилота ИИ</button>
          <button aria-pressed={tab === 'essay-quality'} onClick={() => setTab('essay-quality')}>Оценка эссе</button>
          <button aria-pressed={tab === 'knowledge'} onClick={() => { setRecSource(undefined); setTab('knowledge') }}>Карта знаний</button>
          <button aria-pressed={tab === 'connections'} onClick={() => { setRecSource(undefined); setTab('connections') }}>Связи книг</button>
          <button aria-pressed={tab === 'external'} onClick={() => setTab('external')}>Внешние источники</button>
          <button aria-pressed={tab === 'recommendations'} onClick={() => setTab('recommendations')}>Рекомендации</button>
          <button aria-pressed={tab === 'chat'} onClick={() => setTab('chat')}>Тестовый диалог</button>
          <button aria-pressed={tab === 'jobs'} onClick={() => setTab('jobs')}>Фоновые задания</button>
        </nav>
        {tab === 'interests' && <Interests initial={recSource?.kind === 'interest' ? recSource.id : undefined} />}
        {tab === 'portrait' && <Portrait initial={historyPortrait ?? (recSource?.kind === 'portrait' ? recSource.id : undefined)} />}
        {tab === 'history' && <IntellectualHistory
          openPortrait={id => { setRecSource(undefined); setHistoryPortrait(id); setTab('portrait') }}
          openBook={(book, essay) => { setSource({ book, essay }); setTab('library') }}
          openInterview={(session, reflection) => { setInterviewId(session); setInterviewReflectionId(reflection); setTab('interview') }}
          openReflection={id => { setReflectionId(id); setTab('reflections') }} />}
        {tab === 'quality' && <QualityComparison />}
        {tab === 'essay-quality' && <EssayQuality />}
        {tab === 'interview' && <Interviews initialSession={interviewId} initialReflection={interviewReflectionId} />}
        {tab === 'library' && <Library source={source} openPortrait={id => {
          setRecSource(undefined); setHistoryPortrait(id); setTab('portrait')
        }} />}
        {tab === 'reflections' && <Reflections initialId={reflectionId} openSource={(book, essay) => { setSource({ book, essay }); setTab('library') }} />}
        {tab === 'knowledge' && <KnowledgeMap openSource={openKnowledgeSource}
          initial={recSource?.kind === 'knowledge' || recSource?.kind === 'edge'
            ? { group: recSource.kind === 'edge' ? 'edges' : 'nodes', id: recSource.id } : undefined} />}
        {tab === 'connections' && <BookConnections initial={recSource?.kind === 'connection' ? recSource.id : undefined} openSource={(book, section, offset) => {
          setSource({ book, section, offset }); setTab('library')
        }} />}
        {tab === 'external' && <ExternalSources />}
        {tab === 'recommendations' && <Recommendations openSource={openRecommendation} />}
        {tab === 'chat' && <Chat llmConfigured={status?.llm_configured} />}
        {tab === 'jobs' && <Jobs workerAvailable={status?.worker} />}
      </main>
    </div>
  )
}

function Status({ ok, label, value }: { ok: boolean; label: string; value: string }) {
  return <span className={`status ${ok ? 'good' : 'bad'}`}><i />{label} <strong>{value}</strong></span>
}
