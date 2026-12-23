import { type FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { api, dateTime, errorLabels, errorText, type Job } from './api'

const labels = { queued: 'В очереди', running: 'Выполняется', succeeded: 'Готово', failed: 'Ошибка', cancelled: 'Отменено' }
const sample = 'Робот Фома изучает звёзды.\nЕго напарник считает кометы.'

export function Jobs({ workerAvailable }: { workerAvailable: boolean | undefined }) {
  const [jobs, setJobs] = useState<Job[]>()
  const [draft, setDraft] = useState(sample)
  const [simulate, setSimulate] = useState(false)
  const [busy, setBusy] = useState<string>()
  const [error, setError] = useState('')
  const [loadError, setLoadError] = useState('')
  const intent = useRef<{ key: string; signature: string } | null>(null)
  const refreshing = useRef(false)
  const version = useRef(0)

  const refresh = useCallback(async () => {
    if (refreshing.current) return
    refreshing.current = true
    const current = ++version.current
    try {
      const entries = await api<Job[]>('/jobs')
      if (current === version.current) {
        setJobs(entries)
        setLoadError('')
      }
    } catch (failure) {
      if (current === version.current) setLoadError(errorText(failure))
    } finally { refreshing.current = false }
  }, [])

  useEffect(() => {
    void refresh()
    const interval = setInterval(refresh, 1500)
    return () => { clearInterval(interval); version.current++ }
  }, [refresh])

  function update(job: Job) {
    version.current++
    setJobs(entries => entries?.some(entry => entry.id === job.id)
      ? entries.map(entry => entry.id === job.id ? job : entry)
      : [job, ...(entries ?? [])])
  }

  async function create(event: FormEvent) {
    event.preventDefault()
    if (busy || !draft.trim()) return
    setBusy('create')
    setError('')
    const payload = { type: 'demo', text: draft.trim(), simulate_failure: simulate }
    const signature = JSON.stringify(payload)
    if (intent.current?.signature !== signature) intent.current = { signature, key: crypto.randomUUID() }
    try {
      update(await api<Job>('/jobs', { method: 'POST', body: { ...payload, request_key: intent.current.key } }))
      intent.current = null
    } catch (failure) { setError(errorText(failure)) }
    finally { setBusy(undefined) }
  }

  async function change(job: Job, action: 'retry' | 'cancel') {
    setBusy(job.id)
    setError('')
    try {
      update(await api<Job>(`/jobs/${job.id}/${action}`, { method: 'POST' }))
    } catch (failure) { setError(errorText(failure)); void refresh() }
    finally { setBusy(undefined) }
  }

  return <section className="workspace jobs-workspace" aria-label="Фоновые задания">
    <div className="panel job-form">
      <h2>Демонстрационное задание</h2>
      <p className="muted">Обработчик посчитает непустые строки и слова в вымышленном тексте.</p>
      <form className="composer" onSubmit={create}>
        <label htmlFor="job-text">Тестовый текст</label>
        <textarea id="job-text" rows={4} maxLength={2000} value={draft} onChange={event => setDraft(event.target.value)} required />
        <label className="checkbox"><input type="checkbox" checked={simulate} onChange={event => setSimulate(event.target.checked)} /> Проверить ошибку на первой попытке</label>
        <button className="button primary" disabled={Boolean(busy) || !draft.trim()} type="submit">Запустить задание</button>
      </form>
    </div>
    <div className="panel job-results">
      <div className="panel-heading"><h2>Задания</h2><button className="button compact" onClick={refresh}>Обновить</button></div>
      {workerAvailable === false && <p className="notice">Обработчик недоступен. Принятые задания дождутся его запуска.</p>}
      {error && <p className="notice error" role="alert">{error}</p>}
      {loadError && <p className="notice error" role="alert">{loadError}</p>}
      {!jobs && !loadError && <p className="muted" role="status">Загружаем задания…</p>}
      {jobs?.length === 0 && <p className="muted">Заданий пока нет.</p>}
      <div className="job-list">
        {jobs?.map(job => <article className="job" key={job.id} aria-label={`Задание от ${dateTime.format(new Date(job.created_at))}`}>
          <div className="job-heading"><time dateTime={job.created_at}>{dateTime.format(new Date(job.created_at))}</time><span className={`job-status ${job.status}`}>{labels[job.status]}</span></div>
          <div className="job-progress"><progress max={3} value={job.progress} aria-label="Завершённые шаги" /><span>{job.progress} из 3 шагов</span></div>
          <p className="help">Попытки: {job.attempts} из {job.max_attempts}</p>
          {job.result && <p className="job-result">Непустых строк: <strong>{job.result.lines}</strong> · Слов: <strong>{job.result.words}</strong></p>}
          {job.error_code && <p className="notice error">{errorLabels[job.error_code] ?? 'Ошибка обработки.'}</p>}
          {(job.status === 'queued' || job.status === 'running') && <button className="button compact" disabled={Boolean(busy)} onClick={() => change(job, 'cancel')}>Отменить</button>}
          {job.status === 'failed' && job.attempts < job.max_attempts && <button className="button compact" disabled={Boolean(busy)} onClick={() => change(job, 'retry')}>Повторить задание</button>}
        </article>)}
      </div>
    </div>
  </section>
}
