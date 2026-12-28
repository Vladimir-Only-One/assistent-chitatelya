import { useEffect, useState } from 'react'
import { api, errorText } from '../api'
import { SelectionActions } from '../discussion/Discussion'

type Summary = { id: string; status: string; created_at: string; source_essay_id?: string | null }
type Source = { id: string; section_id: string; start: number; end: number }
type Context = { id: string; version: number; content: string; origin: string; confirmation: string
  sources?: { id: string; text?: string | null; excerpt?: string | null }[] }
type Note = { paragraph: number; kind: string; text: string; context_id: string | null; context_version: number | null
  source: Source | null; context: Context | null; quote?: string | null; translation?: string | null }
type Side = { id: string; created_at: string; historical_at: string | null; history_complete: boolean | null
  settings: { goal: string; mode: string; pages: string; run_version: number; generator: string }
  paragraphs: { text: string; sources: Source[]; unavailable: boolean }[]; notes: Note[]; short_source: boolean }
type Comparison = { compatible: boolean; different_runs: boolean; left: Side; right: Side
  overlaps: { left: number; right: number; section_id: string; start: number; end: number }[]
  context_comparison: { id: string; left: Context | null; right: Context | null }[]
  source_comparison: { side: number; source: Source; shared: boolean }[]
  note_kinds: { common: string[]; left_only: string[]; right_only: string[] } }

const date = (value: string) => new Date(value).toLocaleString('ru-RU')
const kinds: Record<string, string> = { meaning: 'Смысл', interpretation: 'Интерпретация', personal: 'Личная значимость',
  alternative: 'Альтернативный взгляд', external: 'Внешний контекст', question: 'Вопрос' }
const labels: Record<string, string> = { neutral: 'Нейтральный', moderate: 'Умеренный', deep: 'Глубокий',
  direct_statement: 'Прямое высказывание', observation: 'Наблюдение', hypothesis: 'Гипотеза',
  confirmed: 'Подтверждено', unconfirmed: 'Не подтверждено', rejected: 'Отклонено' }

export function ReadingComparison({ bookId, essays, openSource, openPortrait }: { bookId: string; essays: Summary[]
  openSource: (section: string, offset: number) => void; openPortrait?: (id: string) => void }) {
  const ready = essays.filter(e => e.status === 'ready')
  const [open, setOpen] = useState(false)
  const [left, setLeft] = useState('')
  const [right, setRight] = useState('')
  const [result, setResult] = useState<Comparison>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const clear = () => setResult(undefined)
    window.addEventListener('focus', clear)
    return () => window.removeEventListener('focus', clear)
  }, [])

  function toggle() {
    setOpen(!open); setResult(undefined); setError('')
    if (!open) {
      const linked = ready.find(e => e.source_essay_id && ready.some(r => r.id === e.source_essay_id))
      setLeft(linked?.source_essay_id ?? ready[0]?.id ?? '')
      setRight(linked?.id ?? ready[1]?.id ?? '')
    }
  }
  async function compare() {
    setBusy(true); setError(''); setResult(undefined)
    try { setResult(await api<Comparison>(`/books/${bookId}/reading-comparison?` + new URLSearchParams({ left, right }))) }
    catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  return <section className="reading-comparison" aria-label="Сравнение прочтений">
    <button type="button" onClick={toggle}>{open ? 'Закрыть сравнение' : 'Сравнить прочтения'}</button>
    {open && <><h5>Сравнение прочтений</h5>
      {ready.length < 2 ? <p>Для сравнения нужны два готовых эссе этой книги.</p> : <>
        {([['Первое прочтение', left, setLeft], ['Второе прочтение', right, setRight]] as const).map(([label, value, set]) =>
          <label key={label}>{label}<select disabled={busy} value={value} onChange={e => { set(e.target.value); setResult(undefined) }}>
            <option value="">Выберите эссе</option>{ready.map(e => <option key={e.id} value={e.id}>{date(e.created_at)} · {e.id.slice(0, 8)}</option>)}
          </select></label>)}
        <button type="button" disabled={busy || !left || !right || left === right} onClick={() => void compare()}>
          {busy ? 'Загрузка…' : 'Показать сравнение'}</button>
      </>}
      {error && <p role="alert">{error} <button type="button" onClick={() => void compare()}>Повторить</button></p>}
      {result && <><p>Различия акцентов служат поводом для обсуждения. Они не доказывают изменение личности.</p>
        {!result.compatible && <p role="status">Версии оригинала несовместимы. Материалы показаны раздельно.</p>}
        {result.different_runs && <p role="status">Версии анализа различаются. Сопоставление ограничено проверенными координатами.</p>}
        <p>Совпадение диапазонов не означает совпадения смысла. Проверьте выводы по источникам.</p>
        <details><summary>Источники и типы ремарок</summary>
          {result.source_comparison.map(({ side, source, shared }) => <p key={side + source.id}>
            {side ? 'Второе' : 'Первое'} · {!result.compatible ? 'сопоставление невозможно' : shared ? 'есть пересечение' : 'без пересечения'} ·
            <button type="button" onClick={() => openSource(source.section_id, source.start)}>Фрагмент {source.start}–{source.end}</button>
          </p>)}
          <p>Общие типы: {result.note_kinds.common.map(k => kinds[k]).join(', ') || 'нет'}</p>
          <p>Только первое: {result.note_kinds.left_only.map(k => kinds[k]).join(', ') || 'нет'}</p>
          <p>Только второе: {result.note_kinds.right_only.map(k => kinds[k]).join(', ') || 'нет'}</p>
        </details>
        <details open><summary>Личные основания</summary>
          {!result.context_comparison.length && <p>В обоих прочтениях личный контекст отсутствует.</p>}
          {result.context_comparison.map(c => <div key={c.id}><small>ID {c.id}</small>
            {([['Первое', c.left], ['Второе', c.right]] as const).map(([label, value]) => <div key={label}><p>
              {label} · {value ? `v${value.version} · ${labels[value.origin] ?? value.origin} · ${labels[value.confirmation] ?? value.confirmation} · ${value.content}` :
                'не выбран в контекст этого эссе'}</p>
              {value?.sources?.map(s => <small key={s.id}>Основание · {s.text ?? s.excerpt ?? 'Недоступно'}</small>)}
            </div>)}
            {openPortrait && <button type="button" onClick={() => openPortrait(c.id)}>Открыть элемент портрета</button>}
          </div>)}
        </details>
        <div className="comparison-columns">{[result.left, result.right].map((side, i) => <article key={side.id}>
          <h5>{i ? 'Второе' : 'Первое'} прочтение</h5>
          <p>{date(side.created_at)} · анализ v{side.settings.run_version}</p>
          <p>Цель: {side.settings.goal} · {labels[side.settings.mode] ?? side.settings.mode} · {side.settings.pages}</p>
          <p>{side.historical_at ? `Портрет ${date(side.historical_at)} · ${side.history_complete ? 'полный' : 'неполный'} срез` :
            'Обычное чтение · дата прошлого портрета не задана'}</p>
          {side.short_source && <p>Короткий источник ограничивает объём.</p>}
          {side.paragraphs.map((p, index) => <section key={index}><p>{p.text}</p>
            <small>{result.overlaps.some(o => (i ? o.right : o.left) === index) ? 'Есть общий диапазон' : 'Общий диапазон не найден'}</small>
            {p.unavailable && <p>Часть источников недоступна для сопоставления.</p>}
            {p.sources.map(s => <button key={s.id} type="button" onClick={() => openSource(s.section_id, s.start)}>Оригинал {s.start}–{s.end}</button>)}
            {side.notes.map((n, ni) => n.paragraph === index && <aside key={ni}>
              <strong>{kinds[n.kind] ?? n.kind}</strong><p>{n.text}</p>
              {n.quote && <q>{n.quote}</q>}{n.translation && <p>Перевод · {n.translation}</p>}
              {n.context && <p>Основание {n.context.id} · v{n.context.version} · {n.context.content}</p>}
              {n.source && <button type="button" onClick={() => openSource(n.source!.section_id, n.source!.start)}>Источник ремарки</button>}
              <SelectionActions selection={{ essay_id: side.id, paragraph: index, note_index: ni }} />
            </aside>)}
            <SelectionActions selection={{ essay_id: side.id, paragraph: index, note_index: null }} />
          </section>)}
        </article>)}</div>
      </>}
    </>}
  </section>
}
