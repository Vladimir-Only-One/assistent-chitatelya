import { useEffect, useRef, useState } from 'react'
import { api, errorText } from '../api'

type Genre = 'fiction' | 'philosophy' | 'education'
type Claim = { kind: string; text: string; chunk_id: string; quote: string | null }
type Model = { summary: string; themes: string[]; claims: Claim[]; connections: { text: string; chunk_ids: string[] }[]; limitations: string[] }
type Run = {
  id: string; version: number; status: 'queued' | 'running' | 'failed' | 'ready'
  phase: 'split' | 'index' | 'analyze' | 'verify' | 'complete'
  total: number; indexed: number; analyzed: number; requests: number
  settings: { genre: Genre; chunk_size: number; provider: string; max_requests: number }
  error_code: string | null; result: Model | null
}
type Chunk = {
  id: string; section_id: string; position: number; start_char: number; end_char: number
  content: string; heading: string | null; page_number: number | null; score?: number
}

const phases = { split: 'Разбиение', index: 'Индексация', analyze: 'Анализ', verify: 'Проверка', complete: 'Готово' }
const kinds: Record<string, string> = {
  event: 'Событие', character: 'Персонаж', conflict: 'Конфликт', theme: 'Тема', thesis: 'Тезис',
  argument: 'Аргумент', objection: 'Возражение', concept: 'Понятие', interpretation: 'Интерпретация',
}

export function WorkPanel({ bookId, openSource }: { bookId: string; openSource: (section: string, offset: number) => void }) {
  const [runs, setRuns] = useState<Run[]>([])
  const [selected, setSelected] = useState('')
  const [genre, setGenre] = useState<Genre>('fiction')
  const [size, setSize] = useState<800 | 1400>(800)
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<Chunk[]>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const revision = useRef(0)
  const run = runs.find(item => item.id === selected) ?? runs[0]

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      try {
        const current = revision.current
        const rows = await api<Run[]>(`/books/${bookId}/work`)
        if (active && current === revision.current) setRuns(rows)
      } catch (problem) { if (active) setError(errorText(problem)) }
      if (active) timer = setTimeout(refresh, 2500)
    }
    void refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [bookId])

  async function action(fn: () => Promise<void>) {
    setBusy(true); setError('')
    try { await fn() } catch (problem) { setError(errorText(problem)) }
    finally { setBusy(false) }
  }

  async function start(newVersion = false) {
    revision.current++
    const settings = newVersion && run ? run.settings : { genre, chunk_size: size }
    const next = await api<Run>(`/books/${bookId}/work`, { method: 'POST',
      body: { genre: settings.genre, chunk_size: settings.chunk_size, new_version: newVersion } })
    setRuns(old => [next, ...old.filter(item => item.id !== next.id)].sort((a, b) => b.version - a.version))
    setSelected(next.id); setResults(undefined)
  }

  function showChunk(chunk: Chunk, quote?: string | null) {
    const index = quote ? chunk.content.indexOf(quote) : 0
    if (index < 0) throw new Error('Цитата отсутствует в сохранённом фрагменте. Откройте новую версию анализа.')
    const prefix = index > 0 ? Array.from(chunk.content.slice(0, index)).length : 0
    openSource(chunk.section_id, chunk.start_char + prefix)
  }

  function openClaim(id: string, quote?: string | null) {
    if (!run) return
    void action(async () => showChunk(await api<Chunk>(`/books/${bookId}/work/${run.id}/chunks/${id}`), quote))
  }

  return <section className="work-panel" aria-label="Модель произведения">
    <h4>Модель произведения</h4>
    <p>Анализ использует только текст книги. По умолчанию работает локальный тестовый адаптер.</p>
    <form className="library-form" onSubmit={event => { event.preventDefault(); void action(start) }}>
      <label>Жанр<select value={genre} onChange={event => setGenre(event.target.value as Genre)}>
        <option value="fiction">Художественная литература</option><option value="philosophy">Философия</option>
        <option value="education">Учебная литература</option>
      </select></label>
      <label>Размер фрагмента<select value={size} onChange={event => setSize(Number(event.target.value) as 800 | 1400)}>
        <option value={800}>800 символов</option><option value={1400}>1400 символов</option>
      </select></label>
      <button disabled={busy || runs.some(item => item.status === 'queued' || item.status === 'running')}>Анализировать</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {runs.length > 0 && run && <>
      {runs.length > 1 && <label>Версия анализа<select value={run.id} onChange={event => { setSelected(event.target.value); setResults(undefined) }}>
        {runs.map(item => <option key={item.id} value={item.id}>Версия {item.version} · {item.settings.chunk_size}</option>)}
      </select></label>}
      <p role="status">Версия {run.version} · {phases[run.phase]} · {run.status === 'failed' ? 'Ошибка' : run.status === 'ready' ? 'Готово' : 'В обработке'}</p>
      <p>Индексировано {run.indexed} из {run.total}, проанализировано {run.analyzed} из {run.total} · запросов {run.requests}/{run.settings.max_requests}</p>
      {run.status === 'ready' && <button disabled={busy || runs.some(item => item.status === 'queued' || item.status === 'running')}
        onClick={() => void action(() => start(true))}>Создать новую версию анализа</button>}
      {run.status === 'failed' && <><p role="alert">Ошибка обработки: {run.error_code}</p>
        <button disabled={busy} onClick={() => { setGenre(run.settings.genre); setSize(run.settings.chunk_size as 800 | 1400)
          void action(async () => {
            revision.current++
            const next = await api<Run>(`/books/${bookId}/work`, { method: 'POST', body: { genre: run.settings.genre, chunk_size: run.settings.chunk_size } })
            setRuns(old => [next, ...old.filter(item => item.id !== next.id)].sort((a, b) => b.version - a.version))
            setSelected(next.id)
          })
        }}>Повторить анализ</button></>}
      {run.status === 'ready' && run.result && <>
        <h5>Содержание</h5><p>{run.result.summary}</p>
        <h5>Темы</h5><ul>{run.result.themes.map((theme, index) => <li key={index}>{theme}</li>)}</ul>
        <h5>Утверждения и источники</h5><ul>{run.result.claims.map((claim, index) => <li key={index}>
          {kinds[claim.kind] ?? claim.kind} · {claim.quote && claim.text.trim() === claim.quote.trim()
            ? <q>{claim.quote}</q> : <>{claim.text} {claim.quote && <q>{claim.quote}</q>}</>}{' '}
          <button disabled={busy} onClick={() => openClaim(claim.chunk_id, claim.quote)}>Открыть источник</button>
        </li>)}</ul>
        {run.result.connections.map((link, index) => <p key={index}>{link.text} {link.chunk_ids.map((id, i) =>
          <button key={i} onClick={() => openClaim(id)}>Источник {i + 1}</button>)}</p>)}
        {run.result.limitations.map((item, index) => <p key={index}><small>{item}</small></p>)}
        <form className="library-form" onSubmit={event => {
          event.preventDefault()
          void action(async () => setResults(await api<Chunk[]>(`/books/${bookId}/work/${run.id}/search`, { method: 'POST', body: { query, limit: 5 } })))
        }}>
          <label>Запрос по тексту<input required maxLength={500} value={query} onChange={event => setQuery(event.target.value)} /></label>
          <button disabled={busy || !query.trim()}>Найти в тексте</button>
        </form>
        {results && (results.length ? <ol>{results.map(item => <li key={item.id}>
          {item.heading || (item.page_number ? `Страница ${item.page_number}` : `Фрагмент ${item.position + 1}`)} · сходство {item.score?.toFixed(3)}
          <p>{item.content}</p><button onClick={() => showChunk(item)}>Открыть источник</button>
        </li>)}</ol> : <p>Фрагментов не найдено.</p>)}
      </>}
    </>}
  </section>
}
