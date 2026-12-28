import { useEffect, useRef, useState } from 'react'
import { api, errorText } from '../api'

type Item = { id: string; version: number; text: string; reason: string }
type Chapter = { id: string; position: number; heading: string | null }
type ChapterRange = { start_id: string; end_id: string; start_position: number; end_position: number;
  start_heading: string | null; end_heading: string | null }
type Snapshot = { context: Item[]; parts: { section: string; start: number; end: number }[]
  steps: { kind: string }[]; reserve_usd: string; budget_usd?: string; model: string; book_version: number
  goal: string; style: string; pages: string; categories: string[]; blockers?: string[]
  input_limit?: number; output_limits?: Record<string, number>; price_version?: string; exclusions?: Record<string, number>
  planned_requests?: number; reused_steps?: number; reuse?: { plan_id: string }; version?: string
  chapter_range?: ChapterRange | null; genre?: string; source_essay_id?: string | null; discussion_id?: string | null }
type Plan = { id: string; digest: string; snapshot: Snapshot; suggested?: Item[]; state: string; public_demo?: boolean
  essay_id?: string | null; done?: number; uncertain?: number; live_available?: boolean
  progress?: { position: number; state: string; validation_error?: string | null }[]; error_code?: string | null
  usage?: { requests: number; input_tokens: number; output_tokens: number; estimated_usd: string; accounted_usd: string } }
type History = { id: string; digest: string; state: string; essay_id: string | null; created_at: string }
type Essay = { id: string; status: string; created_at: string }

const readingErrors: Record<string, string> = {
  reading_incomplete: 'Ответ модели не завершён. Автоматический повтор запрещён.',
  reading_refused: 'Модель отказалась выполнить запрос.',
  reading_response_failed: 'Провайдер сообщил об ошибке ответа.',
  reading_invalid: 'Ответ не прошёл проверку JSON, структуры или источников.',
}
const validationReasons: Record<string, string> = {
  max_output_tokens: 'Достигнут предел выходных токенов', content_filter: 'Ответ остановлен фильтром',
  unspecified: 'Причина незавершённого ответа не указана', refusal: 'Отказ модели', json: 'Некорректный JSON',
  response_failed: 'Ошибка ответа провайдера', schema: 'Неверная структура', source_id: 'Неверная ссылка', quote: 'Цитата не совпала',
  provenance: 'Происхождение ремарки не соответствует её типу', portrait_link: 'Неверная ссылка на портрет',
  portrait_version: 'Версия портрета не совпала', paragraph: 'Неверный номер абзаца',
  length: 'Объём эссе вне заданных пределов', quote_limit: 'Превышен общий объём цитат',
  source_required: 'Для ремарки нужен источник', legacy_rejected: 'Ответ получен и отклонён. Точная причина ранее не сохранена',
  personal_note: 'Нет обязательной персональной ремарки', processing: 'Ошибка обработки полученного ответа',
}

export function FullReadingPanel({ bookId, openEssay }: { bookId: string; openEssay: (id: string) => void }) {
  const [goal, setGoal] = useState('')
  const [style, setStyle] = useState('first_person')
  const [pages, setPages] = useState('1-2')
  const [genre, setGenre] = useState('fiction')
  const [chapters, setChapters] = useState<Chapter[]>([])
  const [rangeEnabled, setRangeEnabled] = useState(false)
  const [startChapter, setStartChapter] = useState('')
  const [endChapter, setEndChapter] = useState('')
  const [source, setSource] = useState('')
  const [discussion, setDiscussion] = useState('')
  const [turns, setTurns] = useState<{ id: string; state: string; snapshot: { question: string } }[]>([])
  const [essays, setEssays] = useState<Essay[]>([])
  const [history, setHistory] = useState<History[]>([])
  const [plan, setPlan] = useState<Plan>()
  const [selected, setSelected] = useState<string[]>([])
  const [dirty, setDirty] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [demoConsent, setDemoConsent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [partText, setPartText] = useState('')
  const key = useRef(crypto.randomUUID())
  const base = '/books/' + bookId + '/full-readings'

  useEffect(() => {
    let active = true
    api<Chapter[]>(base + '/chapters').then(rows => {
      if (!active) return
      setChapters(rows)
      setStartChapter(old => old || rows[0]?.id || '')
      setEndChapter(old => old || rows.at(-1)?.id || '')
    }).catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [base])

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
  function invalidate() { setPlan(undefined); setConfirmed(false); setDemoConsent(false); setDirty(false); setPartText(''); key.current = crypto.randomUUID() }
  async function preview(useSelection = false) {
    const items = useSelection ? (plan?.suggested ?? plan?.snapshot.context ?? []).filter(i => selected.includes(i.id)).map(({ id, version }) => ({ id, version })) : null
    const next = await api<Plan>(base + '/preview', { method: 'POST',
      body: { goal, style, pages, genre, source_essay_id: source || null, discussion_id: discussion || null, items,
        chapter_range: rangeEnabled ? { start_id: startChapter, end_id: endChapter } : null } })
    setPlan(next); setSelected(next.snapshot.context.map(i => i.id)); setDirty(false); setConfirmed(false); setDemoConsent(false)
    key.current = crypto.randomUUID()
  }
  async function launch(execution: 'fixture' | 'live') {
    if (!plan || !confirmed || dirty) return
    await api(base + '/' + plan.id + '/launch', { method: 'POST',
      body: { digest: plan.digest, request_key: key.current, confirmed: true, execution, demo_consent: demoConsent } })
    setPlan(await api<Plan>(base + '/' + plan.id)); setConfirmed(false); setDemoConsent(false)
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
  async function prepareFinal(pages?: string) {
    if (!plan) return
    const next = await api<Plan>(base + '/' + plan.id + '/prepare-final', { method: 'POST',
      ...(pages ? { body: { pages } } : {}) })
    setPages(next.snapshot.pages)
    setPlan(next); setConfirmed(false); setDirty(false); setPartText(''); key.current = crypto.randomUUID()
    setNotice('Локальный план финального эссе подготовлен. Передача не выполнялась.')
  }
  async function openPlan(id: string) {
    const next = await api<Plan>(base + '/' + id)
    const s = next.snapshot
    setGoal(s.goal); setStyle(s.style); setPages(s.pages)
    if (s.genre) setGenre(s.genre)
    setSource(s.source_essay_id ?? ''); setDiscussion(s.discussion_id ?? '')
    setRangeEnabled(!!s.chapter_range)
    if (s.chapter_range) {
      setStartChapter(s.chapter_range.start_id); setEndChapter(s.chapter_range.end_id)
    }
    setSelected(s.context.map(i => i.id)); setConfirmed(false); setDirty(false); setPartText('')
    key.current = crypto.randomUUID(); setDemoConsent(false); setPlan(next)
  }
  return <section className="library-form" aria-label="Полное персональное чтение">
    <h4>Полное персональное чтение</h4>
    <p>План охватывает выбранные главы или всю книгу. Локальная проверка использует вымышленные ответы. Внешняя отправка по умолчанию запрещена.</p>
    <label>Цель чтения<input maxLength={500} value={goal} onChange={e => { setGoal(e.target.value); invalidate() }} /></label>
    <label>Форма<select value={style} onChange={e => { setStyle(e.target.value); invalidate() }}>
      <option value="first_person">Эссе от первого лица</option><option value="literary">Литературный анализ</option>
    </select></label>
    <label>Объём<select value={pages} onChange={e => { setPages(e.target.value); invalidate() }}>
      {['1-2', '3-4', '5-6', '6-8'].map(p => <option key={p}>{p}</option>)}
    </select></label>
    <label>Тип произведения<select value={genre} onChange={e => { setGenre(e.target.value); invalidate() }}>
      <option value="fiction">Художественная литература</option><option value="philosophy">Философия</option>
      <option value="education">Учебный текст</option>
    </select></label>
    <label><input type="checkbox" checked={rangeEnabled} disabled={!chapters.length} onChange={e => {
      setRangeEnabled(e.target.checked); invalidate()
    }} /> Выбрать диапазон глав</label>
    {rangeEnabled && <>
      <label>Первая глава<select value={startChapter} onChange={e => {
        const id = e.target.value
        setStartChapter(id)
        if (chapters.findIndex(c => c.id === endChapter) < chapters.findIndex(c => c.id === id)) setEndChapter(id)
        invalidate()
      }}>{chapters.map(c => <option key={c.id} value={c.id}>{c.position + 1}. {c.heading || 'Без названия'}</option>)}</select></label>
      <label>Последняя глава включительно<select value={endChapter} onChange={e => {
        setEndChapter(e.target.value); invalidate()
      }}>{chapters.slice(chapters.findIndex(c => c.id === startChapter)).map(c =>
        <option key={c.id} value={c.id}>{c.position + 1}. {c.heading || 'Без названия'}</option>)}</select></label>
    </>}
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
      <p>Модель {plan.snapshot.model} · версия книги {plan.snapshot.book_version} · частей {plan.snapshot.parts.length} · запросов {plan.snapshot.planned_requests ?? plan.snapshot.steps.length}</p>
      {plan.snapshot.reuse && <p>Повторно используются сохранённые шаги: {plan.snapshot.reused_steps}. Анализ книги не повторяется.</p>}
      <p>Цель: {plan.snapshot.goal} · форма {plan.snapshot.style} · объём {plan.snapshot.pages}</p>
      {plan.snapshot.chapter_range && <p>Главы включительно · {plan.snapshot.chapter_range.start_heading} —
        {' '}{plan.snapshot.chapter_range.end_heading}</p>}
      <p>Предел входа {plan.snapshot.input_limit} · пределы выхода {JSON.stringify(plan.snapshot.output_limits)} · тариф {plan.snapshot.price_version}</p>
      <p>Верхний резерв {plan.snapshot.reserve_usd} USD / {plan.snapshot.budget_usd ?? "—"} USD · {plan.snapshot.categories.join(', ')}</p>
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
        {plan.public_demo && plan.live_available && <label>
          <input type="checkbox" checked={demoConsent} disabled={dirty} onChange={e => setDemoConsent(e.target.checked)} />
          Разрешаю передать выбранный текст книги и отмеченные высказывания в OpenAI для этого запуска.
          У меня есть право на передачу материала. Результат и данные будут доступны другим посетителям кабинета.
          Общий лимит тестового кабинета — 5 USD.
        </label>}
        <label><input type="checkbox" checked={confirmed} disabled={dirty} onChange={e => setConfirmed(e.target.checked)} />
          Подтверждаю состав и параметры этого плана</label>
        <button disabled={busy || !confirmed || dirty || !!plan.snapshot.blockers?.length} onClick={() => void run(() => launch('fixture'))}>Запустить локальную проверку</button>
        <button disabled={busy || !confirmed || dirty || !!plan.snapshot.blockers?.length || !plan.live_available || (!!plan.public_demo && !demoConsent)} onClick={() => void run(() => launch('live'))}>Запустить утверждённую передачу</button>
        <button disabled={busy} onClick={() => void run(async () => setPlan(await api<Plan>(base + '/' + plan.id)))}>Проверить отдельное разрешение</button>
      </>}
      {plan.done !== undefined && <p>Сохранено шагов {plan.done} из {plan.snapshot.steps.length}; неопределённых {plan.uncertain ?? 0}.</p>}
      {!!plan.usage?.requests && <p>Учёт: {plan.usage.requests} запросов, вход {plan.usage.input_tokens},
        {' ' }выход {plan.usage.output_tokens}, оценка по тарифу {plan.usage.estimated_usd} USD,
        {' ' }консервативный учёт {plan.usage.accounted_usd} USD.</p>}
      {plan.error_code && <p role="alert">{readingErrors[plan.error_code] ?? `Ошибка: ${plan.error_code}`}</p>}
      {plan.state === 'failed' && (!plan.snapshot.reuse || ['full-reading-5', 'full-reading-6', 'full-reading-7', 'full-reading-8', 'full-reading-9'].includes(plan.snapshot.version ?? '')) &&
        ['source_id', 'quote', 'provenance', 'portrait_link', 'portrait_version', 'paragraph', 'length', 'quote_limit',
          'source_required', 'legacy_rejected', 'personal_note', 'schema'].includes(plan.progress?.at(-1)?.validation_error ?? '') &&
        <div className="button-row">
          <button disabled={busy} onClick={() => void run(() => prepareFinal())}>Подготовить только финальное эссе</button>
          {plan.snapshot.pages === '3-4' && <button disabled={busy} onClick={() => void run(() => prepareFinal('6-8'))}>
            Подготовить эссе вдвое длиннее</button>}
        </div>}
      {!!plan.progress?.length && <details><summary>Покрытие и состояния шагов</summary><ol>
        {plan.progress.map(p => <li key={p.position}>{plan.snapshot.steps[p.position]?.kind} · {p.state}
          {p.validation_error && ` · ${validationReasons[p.validation_error] ?? 'Ошибка проверки'}`}</li>)}
      </ol></details>}
      {['confirmed', 'running'].includes(plan.state) && <button disabled={busy} onClick={() => void run(() => control('pause'))}>Пауза</button>}
      {plan.state === 'paused' && <button disabled={busy} onClick={() => void run(() => control('resume'))}>Продолжить</button>}
      {!['ready', 'revoked'].includes(plan.state) && <button disabled={busy} onClick={() => void run(() => control('revoke'))}>Отозвать план</button>}
      {plan.essay_id && <button onClick={() => openEssay(plan.essay_id!)}>Открыть эссе</button>}
    </article>}
    {!!history.length && <details><summary>История полных прочтений</summary>{history.map(h => <p key={h.id}>
      {new Date(h.created_at).toLocaleString('ru-RU')} · {h.state}{h.essay_id && <button onClick={() => openEssay(h.essay_id!)}>Открыть</button>}
      <button onClick={() => void run(() => openPlan(h.id))}>План</button>
    </p>)}</details>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </section>
}
