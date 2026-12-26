import { useEffect, useRef, useState } from 'react'
import { api, ApiError, errorText } from '../api'

type Source = { id: string; version: number; kind: 'book' | 'portrait' | 'private'
  origin: string; status: string; eligible: boolean; content: { title?: string; text?: string; fragments?: string[] } | null }
type Summary = { id: string; state: 'prepared' | 'confirmed' | 'revoked' | 'expired'; expires_at: string; created_at?: string; essay_id?: string | null }
type Preview = Summary & { digest: string; messages: { role: string; content: string }[]
  selection: { book: { id: string; version: number }; context: { id: string; version: number }[]; fragments: number[]
    mode: 'neutral' | 'moderate'; goal: 'meaning' | 'structure'; pages: '1-2' | '3-4' | '5-6' }
  data: { book: { id: string; version: number; title: string }; goal: string; pages: string
    fragments: { index: number; text: string }[]; context: { id: string; version: number; text: string }[] }
  excluded: { id: string; reason: string }[]; model: string; policy_version: string; price_version: string | null
  input_bytes: number; input_token_bound: number; max_input_tokens: number; max_output_tokens: number
  reserve_usd: string | null; blockers: string[]; external_block_reason: string }
type Fixture = { book_id: string; run_id?: string; status: string }
type Run = { id: string; book_id: string; preview_id: string; digest: string; status: string; error_code: string | null
  fragment_map: { index: number; paragraph_index?: number; chunk_id: string; section_id: string; offset: number }[]
  context: { id: string; version: number; content: string }[]
  result: { words: number; short_source?: boolean; paragraphs: { text: string; sources: string[] }[]
    notes: { kind: string; text: string; chunk_id: string | null; context_version: number | null }[] } | null }

export function ReadingPrivacy() {
  const [opened, setOpened] = useState(false)
  const [sources, setSources] = useState<Source[]>([])
  const [history, setHistory] = useState<Summary[]>([])
  const [more, setMore] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [fragments, setFragments] = useState<number[]>([0, 1])
  const [mode, setMode] = useState<'neutral' | 'moderate'>('neutral')
  const [goal, setGoal] = useState<'meaning' | 'structure'>('meaning')
  const [pages, setPages] = useState<'1-2' | '3-4' | '5-6'>('1-2')
  const [model, setModel] = useState('gpt-6-luna')
  const [input, setInput] = useState(16000)
  const [output, setOutput] = useState(512)
  const [preview, setPreview] = useState<Preview>()
  const [dirty, setDirty] = useState(false)
  const [ack, setAck] = useState(false)
  const [checkStatus, setCheckStatus] = useState<{ kind: 'ok' | 'stale'; text: string }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [deleting, setDeleting] = useState('')
  const [fixture, setFixture] = useState<Fixture>()
  const [preparingBook, setPreparingBook] = useState(false)
  const [reading, setReading] = useState<Run>()
  const requestKeys = useRef<Record<string, string>>({})
  const book = sources.find(s => s.kind === 'book' && s.eligible)
  const base = '/reading-consent'

  const stale = checkStatus?.kind === 'stale'
  const existingRun = history.find(h => h.id === preview?.id)?.essay_id
  useEffect(() => {
    if (!preparingBook || !preview) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const source = preview.selection.book.id
    async function poll() {
      try {
        const next = await api<Fixture>(base + '/sources/' + source + '/prepare-book', { method: 'POST' })
        if (!active) return
        setFixture(next)
        if (next.status === 'ready') { setPreparingBook(false); return }
        if (next.status === 'failed' || next.status === 'delete_failed') {
          setError('Не удалось подготовить тестовую книгу.'); setPreparingBook(false); return
        }
      } catch (e) { if (active) { setError(errorText(e)); setPreparingBook(false) }; return }
      if (active) timer = setTimeout(poll, 1200)
    }
    void poll()
    return () => { active = false; clearTimeout(timer) }
  }, [preparingBook, preview?.id])
  useEffect(() => {
    if (!reading || !['queued', 'running'].includes(reading.status)) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const id = reading.id
    async function poll() {
      try {
        const next = await api<Run>(base + '/runs/' + id)
        if (active) { setReading(next); if (['queued', 'running'].includes(next.status)) timer = setTimeout(poll, 1200) }
      } catch (e) { if (active) setError(errorText(e)) }
    }
    timer = setTimeout(poll, 1200)
    return () => { active = false; clearTimeout(timer) }
  }, [reading?.id, reading?.status])
  async function openReading(id: string) { setReading(await api<Run>(base + '/runs/' + id)) }
  function changed() {
    setDirty(true); setAck(false)
    setCheckStatus(old => old?.kind === 'stale' ? old : undefined)
  }
  function markStale(e: ApiError) {
    setAck(false)
    setCheckStatus({ kind: 'stale', text: e.code === 'not_found'
      ? 'Снимок удалён или недоступен. Подготовьте новый просмотр.' : e.message })
  }
  async function run(fn: () => Promise<void>) {
    setBusy(true); setError('')
    try { await fn() } catch (e) {
      if (preview && e instanceof ApiError && (e.code === 'privacy_stale' || e.code === 'not_found')) markStale(e)
      else setError(errorText(e))
    } finally { setBusy(false) }
  }
  async function refreshHistory() {
    const rows = await api<Summary[]>(base + '/previews')
    setHistory(rows); setMore(rows.length === 20)
  }
  async function loadMore() {
    const rows = await api<Summary[]>(base + '/previews?offset=' + history.length)
    setHistory(old => [...old, ...rows]); setMore(rows.length === 20)
  }
  async function open() {
    setSources(await api<Source[]>(base + '/demo', { method: 'POST' }))
    await refreshHistory()
    setOpened(true)
  }
  async function prepare() {
    if (!book) return
    const context = mode === 'neutral' ? [] : sources.filter(s => selected.includes(s.id))
      .map(({ id, version }) => ({ id, version }))
    const p = await api<Preview>(base + '/previews', { method: 'POST', body: {
      book: { id: book.id, version: book.version }, mode, goal, pages, context, fragments,
      model, max_input_tokens: input, max_output_tokens: output,
    } })
    setPreview(p); setDirty(false); setAck(false); setCheckStatus(undefined)
    setFixture(undefined); setPreparingBook(false); setReading(undefined); await refreshHistory()
  }
  async function load(id: string) {
    const p = await api<Preview>(base + '/previews/' + id)
    setMode(p.selection.mode); setGoal(p.selection.goal); setPages(p.selection.pages)
    setModel(p.model); setInput(p.max_input_tokens); setOutput(p.max_output_tokens)
    setSelected(p.selection.context.map(c => c.id)); setFragments(p.selection.fragments)
    setPreview(p); setAck(false); setDirty(false); setCheckStatus(undefined)
    setFixture(undefined); setPreparingBook(false); setReading(undefined)
  }
  async function checkCurrent(id: string) {
    try {
      const current = await api<Preview>(base + '/previews/' + id)
      setPreview(old => old?.id === id ? { ...old, state: current.state } : old)
      if (current.state !== 'prepared') setAck(false)
      setCheckStatus({ kind: 'ok', text: 'Снимок актуален' })
    } catch (e) {
      if (e instanceof ApiError && (e.code === 'privacy_stale' || e.code === 'not_found')) {
        markStale(e)
      } else {
        throw e
      }
    }
  }
  async function updateSource(id: string, remove: boolean) {
    setSources(await api<Source[]>(base + '/sources/' + id + (remove ? '' : '/revise'),
      { method: remove ? 'DELETE' : 'POST' }))
    setSelected(old => old.filter(x => x !== id)); setDeleting(''); changed()
    if (remove) setPreview(undefined)
    await refreshHistory()
  }
  if (!opened) return <details><summary>Данные для внешней модели</summary>
    <p>Локальный предпросмотр на вымышленных данных. Отправка выключена.</p>
    <button type="button" disabled={busy} onClick={() => void run(open)}>Открыть тестовый набор</button>
    {error && <p role="alert">{error}</p>}
  </details>

  return <section aria-label="Данные для внешней модели">
    <h5>Данные для внешней модели</h5>
    <p>Только вымышленная книга и синтетический портрет. Отправка выключена.</p>
    {!book && <p>Тестовая книга удалена. Предпросмотр недоступен.</p>}
    <fieldset disabled={busy}><legend>Состав запроса</legend>
      <label>Режим<select value={mode} onChange={e => { setMode(e.target.value as typeof mode); changed() }}>
        <option value="neutral">Нейтральный</option><option value="moderate">Умеренный</option>
      </select></label>
      <label>Цель<select value={goal} onChange={e => { setGoal(e.target.value as typeof goal); changed() }}>
        <option value="meaning">Связь решений героев</option><option value="structure">Порядок событий</option>
      </select></label>
      <label>Объём<select value={pages} onChange={e => { setPages(e.target.value as typeof pages); changed() }}>
        <option value="1-2">1–2 страницы</option><option value="3-4">3–4 страницы</option><option value="5-6">5–6 страниц</option>
      </select></label>
      <label>Модель<input value={model} maxLength={100} onChange={e => { setModel(e.target.value); changed() }} /></label>
      <label>Лимит входа<input type="number" min={1} max={16000} value={input}
        onChange={e => { setInput(Number(e.target.value)); changed() }} /></label>
      <label>Лимит выхода<input type="number" min={16} max={2048} value={output}
        onChange={e => { setOutput(Number(e.target.value)); changed() }} /></label>
      {book && <fieldset><legend>{book.content?.title} · v{book.version}</legend>
        {book.content?.fragments?.map((text, i) => <label key={i}><input type="checkbox" checked={fragments.includes(i)}
          onChange={e => { setFragments(old => e.target.checked ? [...old, i] : old.filter(n => n !== i)); changed() }} />{text}</label>)}
      </fieldset>}
      {mode === 'moderate' && <fieldset><legend>Выбранные элементы портрета</legend>
        {sources.filter(s => s.kind === 'portrait' && s.eligible).map(s => <label key={s.id}>
          <input type="checkbox" checked={selected.includes(s.id)} onChange={e => {
            setSelected(old => e.target.checked ? [...old, s.id] : old.filter(id => id !== s.id)); changed()
          }} />{s.origin === 'hypothesis' ? 'Гипотеза' : 'Прямое высказывание'} · v{s.version} · {s.content?.text}
        </label>)}
      </fieldset>}
      <details><summary>Исключённые источники и управление тестовыми данными</summary>
        {sources.map(s => <div key={s.id}>
          <p>{s.kind === 'book' ? 'Тестовая книга' : s.kind === 'private' ? 'Приватная запись' :
            s.status === 'rejected' ? 'Отклонённая гипотеза' : s.status === 'archived' ? 'Архивный элемент' : 'Элемент портрета'}
            {' · '}v{s.version} · {s.eligible ? 'доступен для выбора' : 'исключён'}</p>
          {s.kind === 'portrait' && s.eligible && <button type="button" onClick={() => void run(() => updateSource(s.id, false))}>Изменить тестовый элемент</button>}
          {deleting === s.id ? <><button type="button" onClick={() => void run(() => updateSource(s.id, true))}>Подтвердить удаление источника</button>
            <button type="button" onClick={() => setDeleting('')}>Отмена</button></> :
            <button type="button" onClick={() => setDeleting(s.id)}>Удалить тестовый источник</button>}
        </div>)}
      </details>
      <button type="button" disabled={!book || !fragments.length || !Number.isInteger(input) || input < 1 || input > 16000
        || !Number.isInteger(output) || output < 16 || output > 2048} onClick={() => void run(prepare)}>Подготовить предпросмотр</button>
    </fieldset>
    {preview && <article>
      <h5>Снимок · {preview.state === 'confirmed' ? 'подтверждён' : preview.state === 'revoked' ? 'отозван' : 'подготовлен'}</h5>
      {dirty && <p role="status">Параметры изменились. Подготовьте новый просмотр.</p>}
      {checkStatus && <p role={checkStatus.kind === 'stale' ? 'alert' : 'status'}>{checkStatus.text}</p>}
      <p>{preview.external_block_reason}</p>
      <p>Модель {preview.model || 'не указана'} · политика {preview.policy_version} · цена {preview.price_version ?? 'неизвестна'}</p>
      <p>Вход {preview.input_bytes} байт · оценка до {preview.input_token_bound} токенов · лимиты {preview.max_input_tokens} / {preview.max_output_tokens}</p>
      <p>Резерв {preview.reserve_usd ?? 'не рассчитан'} USD · цитирование до 1200 символов · срок {new Date(preview.expires_at).toLocaleString('ru-RU')}</p>
      {preview.blockers.map(b => <p role="status" key={b}>{b}</p>)}
      {preview.data && <div>
        <p>Книга «{preview.data.book.title}» · {preview.data.book.id} · v{preview.data.book.version}</p>
        <p>Цель: {preview.data.goal} · объём {preview.data.pages}</p>
        <ul>{preview.data.fragments.map(f => <li key={f.index}>Фрагмент {f.index + 1} · {f.text}</li>)}</ul>
        {preview.data.context.map(c => <p key={c.id}>Портрет {c.id} · v{c.version} · {c.text}</p>)}
      </div>}
      <details><summary>Точные сообщения и выбранные данные</summary>
        {preview.messages.map((m, i) => <div key={i}><strong>{m.role}</strong><pre style={{ whiteSpace: 'pre-wrap' }}>{m.content}</pre></div>)}
        {preview.excluded.map(x => <p key={x.id}>Исключён {x.id} · {x.reason}</p>)}
      </details>
      <button type="button" disabled={busy} onClick={() => void run(() => checkCurrent(preview.id))}>Проверить актуальность снимка</button>
      {preview.state === 'prepared' && <><label><input type="checkbox" checked={ack} disabled={dirty || stale || !!preview.blockers.length}
        onChange={e => setAck(e.target.checked)} />Подтверждаю этот снимок локально</label>
        <button type="button" disabled={busy || dirty || stale || !ack || !!preview.blockers.length} onClick={() => void run(async () => {
          setPreview(await api<Preview>(base + '/previews/' + preview.id + '/confirm', { method: 'POST',
            body: { digest: preview.digest, confirmed: true } })); setAck(false); await refreshHistory()
        })}>Подтвердить снимок</button></>}
      {preview.state === 'confirmed' && <button type="button" disabled={busy} onClick={() => void run(async () => {
        await api<void>(base + '/previews/' + preview.id + '/revoke', { method: 'POST' })
        setPreview({ ...preview, state: 'revoked' }); await refreshHistory()
      })}>Отозвать согласие</button>}
      {preview.state === 'confirmed' && !dirty && !stale && <>
        <p>Запуск использует только выбранные вымышленные фрагменты. Внешний запрос не отправляется.</p>
        <button type="button" disabled={busy || preparingBook} onClick={() => { setFixture(undefined); setPreparingBook(true) }}>
          Подготовить тестовую книгу</button>
        {preparingBook && <p role="status">Подготовка книги и анализа…</p>}
        {existingRun ? <button type="button" onClick={() => void run(() => openReading(existingRun))}>
          Открыть результат чтения</button> : <button type="button" disabled={busy || fixture?.status !== 'ready'} onClick={() => void run(async () => {
          const key = requestKeys.current[preview.id] ??= crypto.randomUUID()
          setReading(await api<Run>(base + '/previews/' + preview.id + '/launch', { method: 'POST',
            body: { digest: preview.digest, request_key: key } }))
          await refreshHistory()
        })}>Запустить локальное чтение</button>}
      </>}
      <a href={'/api' + base + '/previews/' + preview.id + '/metadata'} download="reading-consent.json">Экспорт метаданных JSON</a>
    </article>}
    {reading && <article aria-label="Результат локального чтения">
      <h5>Локальное чтение</h5>
      <p>Снимок {reading.preview_id} · SHA-256 {reading.digest}</p>
      <p role="status">{({ queued: 'В очереди', running: 'Выполняется', ready: 'Готово', failed: 'Заблокировано или ошибка' } as Record<string, string>)[reading.status]}</p>
      {reading.error_code && <p role="alert">{reading.error_code === 'privacy_stale' ?
        'Согласие отозвано, истекло или снимок изменился.' : 'Причина: ' + reading.error_code}</p>}
      {reading.result && <>
        <p>Объём {reading.result.words} слов</p>
        {reading.result.short_source && <p>Выбранные фрагменты короче заданного объёма. Дополнительные события не добавлялись.</p>}
        {reading.result.paragraphs.map((p, i) => <p key={i}>{p.text} {p.sources.map(id => {
          const source = reading.fragment_map.find(f => f.chunk_id === id && (f.paragraph_index === undefined || f.paragraph_index === i))
          return source && <a key={id} href={'/api/books/' + reading.book_id + '/sections/' + source.section_id + '?offset=' + source.offset}>
            Источник {source.index + 1}</a>
        })}</p>)}
        {reading.result.notes.map((n, i) => <p key={i}>{n.kind} · {n.text}
          {n.context_version && ' · версия контекста ' + n.context_version}</p>)}
        {reading.context.map(c => <p key={c.id}>Снимок портрета · v{c.version} · {c.content}</p>)}
      </>}
    </article>}
    <details><summary>Локальные снимки</summary>{history.map(h => <div key={h.id}>
      {h.essay_id && <button type="button" disabled={busy} onClick={() => void run(() => openReading(h.essay_id!))}>Открыть результат чтения</button>}
      <button type="button" disabled={busy || h.state === 'expired'} onClick={() => void run(() => load(h.id))}>
        {({ prepared: 'Подготовлен', confirmed: 'Подтверждён', revoked: 'Отозван', expired: 'Истёк' })[h.state]} · {h.id.slice(0, 8)}</button>
      {h.state === 'confirmed' && <button type="button" disabled={busy} onClick={() => void run(async () => {
        await api<void>(base + '/previews/' + h.id + '/revoke', { method: 'POST' })
        if (preview?.id === h.id) setPreview({ ...preview, state: 'revoked' })
        await refreshHistory()
      })}>Отозвать согласие</button>}
      {deleting === h.id ? <><button type="button" onClick={() => void run(async () => {
        await api<void>(base + '/previews/' + h.id, { method: 'DELETE' })
        if (preview?.id === h.id) setPreview(undefined)
        setDeleting(''); await refreshHistory()
      })}>Подтвердить удаление снимка</button><button type="button" onClick={() => setDeleting('')}>Отмена</button></> :
        <button type="button" onClick={() => setDeleting(h.id)}>Удалить снимок</button>}
    </div>)}{more && <button type="button" disabled={busy} onClick={() => void run(loadMore)}>Ещё снимки</button>}</details>
    {error && <p role="alert">{error}</p>}
  </section>
}
