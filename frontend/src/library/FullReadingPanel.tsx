import { useEffect, useRef, useState } from 'react'
import { api, errorText } from '../api'

type Item = { id: string; version: number; text: string; reason: string }
type Snapshot = { context: Item[]; parts: { section: string; start: number; end: number }[]
  steps: { kind: string }[]; reserve_usd: string; model: string; book_version: number
  goal: string; style: string; pages: string; categories: string[]; blockers?: string[]
  input_limit?: number; output_limits?: Record<string, number>; price_version?: string; exclusions?: Record<string, number> }
type Plan = { id: string; digest: string; snapshot: Snapshot; suggested?: Item[]; state: string
  essay_id?: string | null; done?: number; uncertain?: number; live_available?: boolean
  progress?: { position: number; state: string }[]; error_code?: string | null
  usage?: { requests: number; input_tokens: number; output_tokens: number; estimated_usd: string; accounted_usd: string } }
type History = { id: string; digest: string; state: string; essay_id: string | null; created_at: string }
type Essay = { id: string; status: string; created_at: string }

export function FullReadingPanel({ bookId, openEssay }: { bookId: string; openEssay: (id: string) => void }) {
  const [goal, setGoal] = useState('')
  const [style, setStyle] = useState('first_person')
  const [pages, setPages] = useState('1-2')
  const [genre, setGenre] = useState('fiction')
  const [source, setSource] = useState('')
  const [discussion, setDiscussion] = useState('')
  const [turns, setTurns] = useState<{ id: string; state: string; snapshot: { question: string } }[]>([])
  const [essays, setEssays] = useState<Essay[]>([])
  const [history, setHistory] = useState<History[]>([])
  const [plan, setPlan] = useState<Plan>()
  const [selected, setSelected] = useState<string[]>([])
  const [dirty, setDirty] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [partText, setPartText] = useState('')
  const key = useRef(crypto.randomUUID())
  const base = '/books/' + bookId + '/full-readings'

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      try {
        const [h, e] = await Promise.all([api<History[]>(base), api<Essay[]>('/books/' + bookId + '/readings')])
        if (active) { setHistory(h); setEssays(e.filter(x => x.status === 'ready')) }
      } catch (e) { if (active) setError(errorText(e)) }
      if (active) timer = setTimeout(refresh, 4000)
    }
    void refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [base, bookId])

  useEffect(() => {
    let active = true
    if (!source) return
    api<typeof turns>('/books/' + bookId + '/reading-discussions/essay/' + source)
      .then(rows => { if (active) setTurns(rows.filter(r => r.state === 'ready')) })
      .catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [bookId, source])

  useEffect(() => {
    if (!plan || !['confirmed', 'running'].includes(plan.state)) return
    const timer = setTimeout(() => {
      api<Plan>(base + '/' + plan.id).then(next => setPlan(old => old?.id === next.id ? next : old))
        .catch(e => setError(errorText(e)))
    }, 1500)
    return () => clearTimeout(timer)
  }, [base, plan])

  async function run(fn: () => Promise<void>) {
    setBusy(true); setError('')
    try { await fn() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  function invalidate() { setPlan(undefined); setConfirmed(false); setDirty(false); setPartText(''); key.current = crypto.randomUUID() }
  async function preview(useSelection = false) {
    const items = useSelection ? (plan?.suggested ?? []).filter(i => selected.includes(i.id)).map(({ id, version }) => ({ id, version })) : null
    const next = await api<Plan>(base + '/preview', { method: 'POST',
      body: { goal, style, pages, genre, source_essay_id: source || null, discussion_id: discussion || null, items } })
    setPlan(next); setSelected(next.snapshot.context.map(i => i.id)); setDirty(false); setConfirmed(false)
    key.current = crypto.randomUUID()
  }
  async function launch(execution: 'fixture' | 'live') {
    if (!plan || !confirmed || dirty) return
    await api(base + '/' + plan.id + '/launch', { method: 'POST',
      body: { digest: plan.digest, request_key: key.current, confirmed: true, execution } })
    setPlan(await api<Plan>(base + '/' + plan.id)); setConfirmed(false)
  }
  async function control(action: string) {
    if (!plan) return
    const result = await api<{ cleanup_pending?: boolean }>(base + '/' + plan.id + '/' + action, { method: 'POST' })
    if (action === 'revoke') {
      setPlan(undefined); setNotice(result.cleanup_pending ? 'Согласие отозвано. Удаление снимка ожидает доступности журнала.' :
        'Согласие отозвано, локальный снимок удалён.'); return
    }
    setPlan(await api<Plan>(base + '/' + plan.id))
  }
  return <section className="library-form" aria-label="Полное персональное чтение">
    <h4>Полное персональное чтение</h4>
    <p>План охватывает все части книги. Локальная проверка использует вымышленные ответы. Внешняя отправка по умолчанию запрещена.</p>
    <label>Цель чтения<input maxLength={500} value={goal} onChange={e => { setGoal(e.target.value); invalidate() }} /></label>
    <label>Форма<select value={style} onChange={e => { setStyle(e.target.value); invalidate() }}>
      <option value="first_person">Эссе от первого лица</option><option value="literary">Литературный анализ</option>
    </select></label>
    <label>Объём<select value={pages} onChange={e => { setPages(e.target.value); invalidate() }}>
      {['1-2', '3-4', '5-6'].map(p => <option key={p}>{p}</option>)}
    </select></label>
    <label>Тип произведения<select value={genre} onChange={e => { setGenre(e.target.value); invalidate() }}>
      <option value="fiction">Художественная литература</option><option value="philosophy">Философия</option>
      <option value="education">Учебный текст</option>
    </select></label>
    <label>Предыдущее прочтение<select value={source} onChange={e => {
      setSource(e.target.value); setDiscussion(''); setTurns([]); invalidate()
    }}>
      <option value="">Первое прочтение</option>{essays.map(e => <option key={e.id} value={e.id}>{new Date(e.created_at).toLocaleString('ru-RU')} · {e.id.slice(0, 8)}</option>)}
    </select></label>
    {source && !!turns.length && <label>Связанная реплика обсуждения<select value={discussion} onChange={e => {
      setDiscussion(e.target.value); invalidate()
    }}><option value="">Без ссылки</option>{turns.map(t => <option key={t.id} value={t.id}>{t.snapshot.question}</option>)}</select></label>}
    <button disabled={busy || !goal.trim()} onClick={() => void run(() => preview())}>Подготовить локальный план</button>
    {plan && <article>
      <h5>План · {plan.state}</h5>
      <p>Модель {plan.snapshot.model} · версия книги {plan.snapshot.book_version} · частей {plan.snapshot.parts.length} · запросов {plan.snapshot.steps.length}</p>
      <p>Цель: {plan.snapshot.goal} · форма {plan.snapshot.style} · объём {plan.snapshot.pages}</p>
      <p>Предел входа {plan.snapshot.input_limit} · пределы выхода {JSON.stringify(plan.snapshot.output_limits)} · тариф {plan.snapshot.price_version}</p>
      <p>Верхний резерв {plan.snapshot.reserve_usd} USD · {plan.snapshot.categories.join(', ')}</p>
      {plan.snapshot.blockers?.map(b => <p role="alert" key={b}>{b}</p>)}
      <small>SHA-256 {plan.digest}</small>
      {plan.state === 'prepared' && <>
        <h6>Выбранные высказывания</h6>
        <p>До шести элементов. Исключённые категории остаются локальными.</p>
        {Object.entries(plan.snapshot.exclusions ?? {}).map(([reason, count]) => <small key={reason}>{reason} · {count} </small>)}
        {(plan.suggested ?? plan.snapshot.context).map(i => <label key={i.id}>
          <input type="checkbox" checked={selected.includes(i.id)} onChange={e => {
            setSelected(old => e.target.checked ? [...old, i.id] : old.filter(id => id !== i.id))
            setDirty(true); setConfirmed(false)
          }} /> {i.text} · v{i.version} <small>{i.reason}</small>
        </label>)}
        {dirty && <button disabled={busy || selected.length > 6} onClick={() => void run(() => preview(true))}>Обновить план с выбором</button>}
        <details><summary>Части книги и координаты передачи</summary><ol>{plan.snapshot.parts.map((p, i) =>
          <li key={i}>{p.section} · {p.start}–{p.end} <button onClick={() => void run(async () => {
            const text = await api<{ content: string }>('/books/' + bookId + '/sections/' + p.section + '?offset=' + p.start + '&limit=' + (p.end - p.start))
            setPartText(text.content)
          })}>Показать текст части {i + 1}</button></li>)}</ol>
          {partText && <pre className="library-text">{partText}</pre>}
        </details>
        <label><input type="checkbox" checked={confirmed} disabled={dirty} onChange={e => setConfirmed(e.target.checked)} />
          Подтверждаю состав и параметры этого плана</label>
        <button disabled={busy || !confirmed || dirty || !!plan.snapshot.blockers?.length} onClick={() => void run(() => launch('fixture'))}>Запустить локальную проверку</button>
        <button disabled={busy || !confirmed || dirty || !!plan.snapshot.blockers?.length || !plan.live_available} onClick={() => void run(() => launch('live'))}>Запустить утверждённую передачу</button>
        <button disabled={busy} onClick={() => void run(async () => setPlan(await api<Plan>(base + '/' + plan.id)))}>Проверить отдельное разрешение</button>
      </>}
      {plan.done !== undefined && <p>Сохранено шагов {plan.done} из {plan.snapshot.steps.length}; неопределённых {plan.uncertain ?? 0}.</p>}
      {!!plan.usage?.requests && <p>Учёт: {plan.usage.requests} запросов, вход {plan.usage.input_tokens},
        {' ' }выход {plan.usage.output_tokens}, оценка по тарифу {plan.usage.estimated_usd} USD,
        {' ' }консервативный учёт {plan.usage.accounted_usd} USD.</p>}
      {plan.error_code && <p role="alert">Ошибка: {plan.error_code}</p>}
      {!!plan.progress?.length && <details><summary>Покрытие и состояния шагов</summary><ol>
        {plan.progress.map(p => <li key={p.position}>{plan.snapshot.steps[p.position]?.kind} · {p.state}</li>)}
      </ol></details>}
      {['confirmed', 'running'].includes(plan.state) && <button disabled={busy} onClick={() => void run(() => control('pause'))}>Пауза</button>}
      {plan.state === 'paused' && <button disabled={busy} onClick={() => void run(() => control('resume'))}>Продолжить</button>}
      {!['ready', 'revoked'].includes(plan.state) && <button disabled={busy} onClick={() => void run(() => control('revoke'))}>Отозвать план</button>}
      {plan.essay_id && <button onClick={() => openEssay(plan.essay_id!)}>Открыть эссе</button>}
    </article>}
    {!!history.length && <details><summary>История полных прочтений</summary>{history.map(h => <p key={h.id}>
      {new Date(h.created_at).toLocaleString('ru-RU')} · {h.state}{h.essay_id && <button onClick={() => openEssay(h.essay_id!)}>Открыть</button>}
      <button onClick={() => void run(async () => setPlan(await api<Plan>(base + '/' + h.id)))}>План</button>
    </p>)}</details>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </section>
}
