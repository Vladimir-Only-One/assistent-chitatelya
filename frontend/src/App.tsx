import { useEffect, useState } from 'react'
import { api, type Readiness } from './api'
import { Chat } from './Chat'
import { Jobs } from './Jobs'
import { Interests } from './interests/Interests'
import { Portrait } from './portrait/Portrait'
import { Interviews } from './interview/Interviews'
import { Library } from './library/Library'
import { Reflections } from './discussion/Discussion'

type Tab = 'chat' | 'jobs' | 'interests' | 'portrait' | 'interview' | 'library' | 'reflections'

export function App() {
  const [tab, setTab] = useState<Tab>('chat')
  const [source, setSource] = useState<{ book: string; essay: string }>()
  const [status, setStatus] = useState<Readiness | null>()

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
          <button aria-pressed={tab === 'interview'} onClick={() => setTab('interview')}>Интервью</button>
          <button aria-pressed={tab === 'library'} onClick={() => { setSource(undefined); setTab('library') }}>Библиотека</button>
          <button aria-pressed={tab === 'reflections'} onClick={() => setTab('reflections')}>Вопросы и размышления</button>
          <button aria-pressed={tab === 'chat'} onClick={() => setTab('chat')}>Тестовый диалог</button>
          <button aria-pressed={tab === 'jobs'} onClick={() => setTab('jobs')}>Фоновые задания</button>
        </nav>
        {tab === 'interests' && <Interests />}
        {tab === 'portrait' && <Portrait />}
        {tab === 'interview' && <Interviews />}
        {tab === 'library' && <Library source={source} />}
        {tab === 'reflections' && <Reflections openSource={(book, essay) => { setSource({ book, essay }); setTab('library') }} />}
        {tab === 'chat' && <Chat llmConfigured={status?.llm_configured} />}
        {tab === 'jobs' && <Jobs workerAvailable={status?.worker} />}
      </main>
    </div>
  )
}

function Status({ ok, label, value }: { ok: boolean; label: string; value: string }) {
  return <span className={`status ${ok ? 'good' : 'bad'}`}><i />{label} <strong>{value}</strong></span>
}
