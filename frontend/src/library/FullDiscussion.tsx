import { useEffect, useState } from 'react'
import { api, errorText } from '../api'

type Preview = { id: string; thread_id: string; digest: string; live_available?: boolean
  snapshot: { question: string; essay_text: string; note: string | null; source: { text: string }
    history: { question: string; reply: string }[]; reserve_usd: string; model: string
    input_limit?: number; output_limit?: number } }
type Reply = { text: string; quote: string }

export function FullDiscussion({ bookId, essayId, paragraph, noteIndex }: { bookId: string; essayId: string; paragraph: number; noteIndex?: number }) {
  const [open, setOpen] = useState(false)
  const [question, setQuestion] = useState('')
  const [preview, setPreview] = useState<Preview>()
  const [thread, setThread] = useState<string>()
  const [replies, setReplies] = useState<{ question: string; reply: Reply }[]>([])
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const base = '/books/' + bookId + '/reading-discussions'
  useEffect(() => {
    if (!open) return
    let active = true
    api<{ thread_id: string; state: string; snapshot: { paragraph: number; note_index: number | null; question: string }; result: Reply | null }[]>(base + '/essay/' + essayId)
      .then(rows => {
        if (!active) return
        const matching = rows.filter(r => r.snapshot.paragraph === paragraph && r.snapshot.note_index === (noteIndex ?? null) && r.state === 'ready')
        setReplies(matching.map(r => ({ question: r.snapshot.question, reply: r.result! })))
        setThread(matching.at(-1)?.thread_id)
      }).catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [open, base, essayId, paragraph, noteIndex])
  async function run(fn: () => Promise<void>) {
    setBusy(true); setError('')
    try { await fn() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  async function prepare() {
    setPreview(await api<Preview>(base + '/preview', { method: 'POST',
      body: { essay_id: essayId, paragraph, note_index: noteIndex ?? null, question, thread_id: thread ?? null } }))
    setConfirmed(false)
  }
  async function send(execution: 'fixture' | 'live') {
    if (!preview || !confirmed) return
    const result = await api<{ thread_id: string; result: Reply }>(base + '/' + preview.id + '/confirm',
      { method: 'POST', body: { digest: preview.digest, confirmed: true, execution } })
    setThread(result.thread_id); setReplies(old => [...old, { question: preview.snapshot.question, reply: result.result }])
    setQuestion(''); setPreview(undefined); setConfirmed(false)
  }
  return <div className="discussion-actions">
    <button onClick={() => setOpen(!open)}>{open ? 'Скрыть обсуждение' : 'Обсудить с отдельным согласием'}</button>
    {open && <>
      {replies.map((r, i) => <section key={i}><p>Вы: {r.question}</p><p>Собеседник: {r.reply.text}</p><q>{r.reply.quote}</q></section>)}
      {thread && <button disabled={busy} onClick={() => {
        if (window.confirm('Удалить историю этого обсуждения?')) void run(async () => {
          await api<void>(base + '/threads/' + thread, { method: 'DELETE' })
          setThread(undefined); setReplies([]); setPreview(undefined); setConfirmed(false)
        })
      }}>Удалить обсуждение</button>}
      <label>Возражение или вопрос<textarea maxLength={1200} value={question} onChange={e => {
        setQuestion(e.target.value); setPreview(undefined); setConfirmed(false)
      }} /></label>
      <button disabled={busy || !question.trim()} onClick={() => void run(prepare)}>Предпросмотр реплики</button>
      {preview && <article><h6>Состав отдельной передачи</h6>
        <p>Модель {preview.snapshot.model} · резерв {preview.snapshot.reserve_usd} USD</p>
        <p>Предел входа {preview.snapshot.input_limit} · выхода {preview.snapshot.output_limit} токенов</p>
        <p>Вопрос: {preview.snapshot.question}</p><p>Абзац: {preview.snapshot.essay_text}</p>
        {preview.snapshot.note && <p>Ремарка: {preview.snapshot.note}</p>}
        <details><summary>Фрагмент и история</summary><pre>{preview.snapshot.source.text}</pre>
          {preview.snapshot.history.map((h, i) => <p key={i}>{h.question} — {h.reply}</p>)}</details>
        <small>SHA-256 {preview.digest}</small>
        <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> Подтверждаю этот состав</label>
        <button disabled={busy || !confirmed} onClick={() => void run(() => send('fixture'))}>Ответ локального собеседника</button>
        <button disabled={busy || !confirmed || !preview.live_available} onClick={() => void run(() => send('live'))}>Отправить по отдельному разрешению</button>
        <button disabled={busy} onClick={() => void run(async () => {
          const result = await api<{ live_available: boolean }>(base + '/' + preview.id + '/availability')
          setPreview(old => old ? { ...old, ...result } : old)
        })}>Проверить отдельное разрешение</button>
      </article>}
      {error && <p role="alert">{error}</p>}
    </>}
  </div>
}
