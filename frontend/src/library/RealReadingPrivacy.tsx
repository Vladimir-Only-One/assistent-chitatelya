import { useState } from 'react'
import { api, ApiError, errorText } from '../api'
import type { Book, BookDetail, SectionText } from './types'

type Item = { id: string; version: number; content: string }
type Candidates = { allowed: Item[]; excluded: { id: string; reason: string }[] }
type Fragment = { section_id: string; offset: number; length: number; text: string }
type Preview = {
  id: string; state: 'prepared' | 'confirmed' | 'revoked'; digest: string; expires_at: string
  model: string; policy_version: string; price_version: string | null; reserve_usd: string | null
  input_token_bound: number; max_input_tokens: number; max_output_tokens: number; blockers: string[]
  messages: { role: string; content: string }[]
  data: { book_id: string; book_version: number; goal: string; fragments: Fragment[]; context: { id: string; version: number; text: string }[] }
}
type History = { id: string; state: 'prepared' | 'confirmed' | 'revoked' | 'expired' }
const base = '/real-reading-privacy'

export function RealReadingPrivacy() {
  const [opened, setOpened] = useState(false)
  const [books, setBooks] = useState<Book[]>([])
  const [candidates, setCandidates] = useState<Candidates>()
  const [book, setBook] = useState<BookDetail>()
  const [section, setSection] = useState('')
  const [offset, setOffset] = useState(0)
  const [length, setLength] = useState(200)
  const [fragments, setFragments] = useState<Fragment[]>([])
  const [items, setItems] = useState<string[]>([])
  const [goal, setGoal] = useState('meaning')
  const [model, setModel] = useState('gpt-6-luna')
  const [input, setInput] = useState(16000)
  const [output, setOutput] = useState(512)
  const [preview, setPreview] = useState<Preview>()
  const [history, setHistory] = useState<History[]>([])
  const [hasMore, setHasMore] = useState(false)
  const [deleting, setDeleting] = useState('')
  const [ack, setAck] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function run(action: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('')
    try { await action() } catch (e) {
      if (e instanceof ApiError && ['real_preview_stale', 'not_found'].includes(e.code ?? '')) {
        setPreview(undefined); setAck(false); setDirty(true)
      }
      setError(e instanceof Error && !(e instanceof ApiError) ? e.message : errorText(e))
    }
    finally { setBusy(false) }
  }
  function changed() { setDirty(true); setAck(false) }
  async function refreshHistory() {
    const saved = await api<History[]>(base + '/previews')
    setHistory(saved); setHasMore(saved.length === 30)
  }
  async function moreHistory() {
    const next = await api<History[]>(base + '/previews?offset=' + history.length)
    setHistory(old => [...old, ...next]); setHasMore(next.length === 30)
  }
  async function open() {
    const [list, options, saved] = await Promise.all([
      api<Book[]>('/books'), api<Candidates>(base + '/candidates'), api<History[]>(base + '/previews')])
    setHistory(saved); setHasMore(saved.length === 30)
    setBooks(list.filter(b => b.status === 'ready')); setCandidates(options); setOpened(true)
  }
  async function selectBook(id: string) {
    setBook(undefined); setSection(''); setFragments([]); setItems([]); changed()
    if (id) {
      const detail = await api<BookDetail>('/books/' + id)
      setBook(detail); setSection(detail.sections[0]?.id ?? '')
    }
  }
  async function addFragment() {
    if (!book || !section) return
    const part = await api<SectionText>(`/books/${book.id}/sections/${section}?offset=${offset}&limit=${length}`)
    if (Array.from(part.content).length !== length) throw new Error('Фрагмент выходит за границы раздела.')
    setFragments(old => [...old, { section_id: section, offset, length, text: part.content }]); changed()
  }
  async function prepare() {
    if (!book || !candidates) return
    const p = await api<Preview>(base + '/previews', { method: 'POST', body: {
      book_id: book.id, book_version: book.version,
      fragments: fragments.map(({ section_id, offset, length }) => ({ section_id, offset, length })),
      items: candidates.allowed.filter(i => items.includes(i.id)).map(({ id, version }) => ({ id, version })),
      goal, model, max_input_tokens: input, max_output_tokens: output,
    } })
    setPreview(p); setDirty(false); setAck(false); await refreshHistory()
  }
  if (!opened) return <section><h3>Локальный просмотр материалов</h3>
    <p>Выбор книги и портрета остаётся на этом компьютере. Отправка отключена.</p>
    <button disabled={busy} onClick={() => void run(open)}>Открыть выбор материалов</button>
    {error && <p role="alert">{error}</p>}</section>

  return <section aria-label="Локальный просмотр материалов">
    <h3>Локальный просмотр материалов</h3>
    <p>Отправка отключена. Выберите книгу, фрагменты и при необходимости высказывания. По умолчанию портрет не выбран.</p>
    <fieldset disabled={busy}>
      <label>Книга для просмотра<select value={book?.id ?? ''} onChange={e => void run(() => selectBook(e.target.value))}>
        <option value="">Выберите книгу</option>{books.map(b => <option key={b.id} value={b.id}>{b.title}</option>)}
      </select></label>
      {book && <>
        <button onClick={() => void run(() => selectBook(book.id))}>Обновить книгу и выбор</button>
        <label>Раздел<select value={section} onChange={e => { setSection(e.target.value); changed() }}>
          {book.sections.map(s => <option key={s.id} value={s.id}>{s.heading ?? `Раздел ${s.position + 1}`}</option>)}
        </select></label>
        <label>Смещение в символах<input type="number" min={0} value={offset} onChange={e => setOffset(Number(e.target.value))} /></label>
        <label>Длина фрагмента<input type="number" min={1} max={400} value={length} onChange={e => setLength(Number(e.target.value))} /></label>
        <button disabled={!section || fragments.length >= 3 || !Number.isInteger(offset) || offset < 0 ||
          !Number.isInteger(length) || length < 1 || length > 400} onClick={() => void run(addFragment)}>Добавить фрагмент</button>
        {fragments.map((f, index) => <p key={index}>{f.offset} + {f.length} · {f.text}{' '}
          <button onClick={() => { setFragments(old => old.filter((_, i) => i !== index)); changed() }}>Убрать</button></p>)}
      </>}
      <fieldset><legend>Разрешённые высказывания портрета</legend>
        {candidates?.allowed.map(i => <label key={i.id}><input type="checkbox" checked={items.includes(i.id)}
          disabled={!items.includes(i.id) && items.length >= 6} onChange={e => {
            setItems(old => e.target.checked ? [...old, i.id] : old.filter(id => id !== i.id)); changed()
          }} />{i.content} · v{i.version}</label>)}
        <details><summary>Причины исключения</summary>{candidates?.excluded.map(i =>
          <p key={i.id}>{i.id.slice(0, 8)} · {i.reason}</p>)}</details>
      </fieldset>
      <label>Цель<select value={goal} onChange={e => { setGoal(e.target.value); changed() }}>
        <option value="meaning">Связь решений героев</option><option value="structure">Порядок событий</option>
      </select></label>
      <label>Модель для расчёта<input value={model} onChange={e => { setModel(e.target.value); changed() }} /></label>
      <label>Лимит входа<input type="number" min={1} max={16000} value={input} onChange={e => { setInput(Number(e.target.value)); changed() }} /></label>
      <label>Лимит выхода<input type="number" min={16} max={2048} value={output} onChange={e => { setOutput(Number(e.target.value)); changed() }} /></label>
      <button disabled={!book || !fragments.length || !model} onClick={() => void run(prepare)}>Подготовить локальный снимок</button>
      <button onClick={() => void run(async () => { setCandidates(await api<Candidates>(base + '/candidates')); changed() })}>
        Обновить список портрета</button>
    </fieldset>
    {preview && <article>
      <h4>Локальный снимок · {preview.state}</h4>
      <p>Модель {preview.model} · политика {preview.policy_version} · цена {preview.price_version ?? 'неизвестна'}</p>
      <p>Вход до {preview.input_token_bound} токенов · лимиты {preview.max_input_tokens} / {preview.max_output_tokens}
        {' · '}резерв {preview.reserve_usd ?? 'не рассчитан'} USD</p>
      <p>Срок {new Date(preview.expires_at).toLocaleString('ru-RU')}</p>
      <p>Книга {preview.data.book_id} · v{preview.data.book_version} · цель {preview.data.goal}</p>
      {preview.blockers.map(b => <p role="alert" key={b}>{b}</p>)}
      {preview.data.fragments.map((f, i) => <p key={i}>{f.section_id} · {f.offset} + {f.length} · {f.text}</p>)}
      {preview.data.context.map(i => <p key={i.id}>Портрет v{i.version} · {i.text}</p>)}
      <details><summary>Точные сообщения</summary>{preview.messages.map((m, i) =>
        <div key={i}><strong>{m.role}</strong><pre style={{ whiteSpace: 'pre-wrap' }}>{m.content}</pre></div>)}</details>
      {dirty && <p role="status">Выбор изменён. Подготовьте новый снимок.</p>}
      <button disabled={busy} onClick={() => void run(async () => {
        await api(base + '/previews/' + preview.id); setNotice('Снимок актуален.')
      })}>Проверить актуальность</button>
      {preview.state === 'prepared' && <>
        <label><input type="checkbox" checked={ack} disabled={dirty || !!preview.blockers.length}
          onChange={e => setAck(e.target.checked)} />Подтверждаю только локальный снимок</label>
        <button disabled={busy || dirty || !ack || !!preview.blockers.length} onClick={() => void run(async () => {
          setPreview(await api<Preview>(base + '/previews/' + preview.id + '/confirm', {
            method: 'POST', body: { digest: preview.digest, confirmed: true },
          })); setAck(false); setNotice('Снимок подтверждён локально. Отправка отключена.'); await refreshHistory()
        })}>Подтвердить локально</button>
      </>}
      <button disabled={busy || preview.state === 'revoked'} onClick={() => void run(async () => {
        await api(base + '/previews/' + preview.id + '/revoke', { method: 'POST' })
        setPreview(undefined); setNotice('Согласие отозвано, содержимое снимка удалено.'); await refreshHistory()
      })}>Отозвать согласие</button>
      <a href={'/api' + base + '/previews/' + preview.id + '/metadata'} download="reading-preview-metadata.json">Экспорт метаданных</a>
      {deleting === preview.id ? <><button disabled={busy} onClick={() => void run(async () => {
        await api(base + '/previews/' + preview.id, { method: 'DELETE' })
        setPreview(undefined); setDeleting(''); setNotice('Снимок удалён.'); await refreshHistory()
      })}>Подтвердить удаление снимка</button><button onClick={() => setDeleting('')}>Отмена</button></> :
      <button disabled={busy} onClick={() => setDeleting(preview.id)}>Удалить снимок</button>}
    </article>}
    <details><summary>История локальных снимков</summary>
      {history.map(h => <div key={h.id}>
        <p>{h.id.slice(0, 8)} · {h.state}</p>
        {(h.state === 'prepared' || h.state === 'confirmed') && <button onClick={() => void run(async () => {
          setPreview(await api<Preview>(base + '/previews/' + h.id)); setAck(false); setDirty(false)
        })}>Открыть снимок</button>}
        {h.state !== 'revoked' && <button onClick={() => void run(async () => {
          await api(base + '/previews/' + h.id + '/revoke', { method: 'POST' })
          if (preview?.id === h.id) setPreview(undefined)
          await refreshHistory(); setNotice('Согласие отозвано.')
        })}>Отозвать</button>}
        {deleting === h.id ? <button onClick={() => void run(async () => {
          await api(base + '/previews/' + h.id, { method: 'DELETE' })
          if (preview?.id === h.id) setPreview(undefined)
          setDeleting(''); await refreshHistory()
        })}>Подтвердить удаление</button> : <button onClick={() => setDeleting(h.id)}>Удалить</button>}
      </div>)}
      {hasMore &&
        <button onClick={() => void run(moreHistory)}>Ещё снимки</button>}
    </details>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
  </section>
}
