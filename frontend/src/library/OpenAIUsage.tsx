import { useEffect, useState } from 'react'
import { api, errorText } from '../api'

type UsageEntry = {
  id: string; created_at: string; model: string; operation: string
  status: 'succeeded' | 'unknown' | 'reserved' | 'cancelled'
  input_tokens: number | null; output_tokens: number | null; cached_tokens: number | null
  accounted_usd: string | null; estimated_usage_usd: string | null
}
type UsageReport = {
  completed: number; unknown: number; pending: number; history_count: number
  page: number; page_size: number; accounted_usd: string; provisional_usd: string
  estimated_usd: string | null; missing_estimates: number; history: UsageEntry[]
}

function usd(value: string | null) {
  if (value === null) return 'Нет данных'
  const trimmed = value.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value
  return `${trimmed} USD`
}

const states: Record<UsageEntry['status'], string> = {
  succeeded: 'Выполнен', unknown: 'Исход неизвестен', reserved: 'Ожидает результата', cancelled: 'Резерв отменён',
}

function date(value: string) {
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString('ru-RU')
}

export function OpenAIUsage({ bookId }: { bookId?: string }) {
  const [page, setPage] = useState(0)
  const [revision, setRevision] = useState(0)
  const [report, setReport] = useState<UsageReport>()
  const [error, setError] = useState('')
  const path = bookId ? `/books/${bookId}/usage` : '/books/unlinked-usage'
  useEffect(() => {
    let active = true
    setError(''); setReport(undefined)
    api<UsageReport>(`${path}?page=${page}`).then(value => {
      if (active) setReport(value)
    }).catch(problem => { if (active) setError(errorText(problem)) })
    return () => { active = false }
  }, [path, page, revision])

  return <section className="openai-usage" aria-label="Расходы OpenAI">
    <h4>Расходы OpenAI</h4>
    {error && <p role="alert">{error}</p>}
    {!report && !error && <p>Загрузка расходов…</p>}
    {report && <>
      <p>Учтено: {usd(report.accounted_usd)}</p>
      <p>Расчёт по токенам: {usd(report.estimated_usd)}
        {report.missing_estimates > 0 && report.estimated_usd !== null && ' (не по всем запросам)'}</p>
      <p>Выполнено запросов: {report.completed} · Неопределённых исходов: {report.unknown}</p>
      {report.pending > 0 && <p>Ожидают результата: {report.pending}</p>}
      {Number(report.provisional_usd) > 0 && <p>В учтённую сумму включено предварительное начисление
        {' '}{usd(report.provisional_usd)} по запросам без подтверждённого исхода. Оно может содержать резерв.</p>}
      <details>
        <summary>История запросов ({report.history_count})</summary>
        {report.history.length === 0 ? <p>Запросов нет.</p> : <ul>
          {report.history.map(entry => <li key={entry.id}>
            <p>{date(entry.created_at)} · {entry.model} · {entry.operation} · {states[entry.status]}</p>
            <p>Токены входа / выхода / кэша: {entry.input_tokens ?? '—'} / {entry.output_tokens ?? '—'} / {entry.cached_tokens ?? '—'}</p>
            <p>Учтено: {usd(entry.accounted_usd)} · Расчёт по токенам: {usd(entry.estimated_usage_usd)}</p>
            {(entry.status === 'unknown' || entry.status === 'reserved') && entry.estimated_usage_usd === null &&
              <p>Учтённая сумма предварительная.</p>}
          </li>)}
        </ul>}
        {report.history_count > report.page_size && <div className="library-actions">
          <button disabled={page === 0} onClick={() => setPage(page - 1)}>Назад</button>
          <span>Страница {page + 1} из {Math.ceil(report.history_count / report.page_size)}</span>
          <button disabled={(page + 1) * report.page_size >= report.history_count} onClick={() => setPage(page + 1)}>Далее</button>
        </div>}
      </details>
    </>}
    <button onClick={() => setRevision(value => value + 1)}>Обновить расходы</button>
  </section>
}

export function UnlinkedUsage() {
  const [opened, setOpened] = useState(false)
  return <details onToggle={event => setOpened(event.currentTarget.open)}>
    <summary>Общий учёт — запросы без привязки к книге</summary>
    {opened && <OpenAIUsage />}
  </details>
}
