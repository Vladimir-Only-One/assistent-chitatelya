import { useCallback, useEffect, useRef, useState } from 'react'
import { api, dateTime, errorText } from '../api'
import { type InterestChange, type InterestValues, statusLabels, type TopicSnapshot } from './types'

const labels = {
  topic_created: 'Тема добавлена',
  topic_updated: 'Тема изменена',
  preference_saved: 'Отношение сохранено',
  preference_reset: 'Оценка сброшена',
}

export function TopicHistory({ topicId, version }: { topicId: string; version: number }) {
  const [open, setOpen] = useState(false)
  const [changes, setChanges] = useState<InterestChange[]>()
  const [error, setError] = useState('')
  const request = useRef(0)
  const load = useCallback(async () => {
    const current = ++request.current
    setError('')
    setChanges(undefined)
    try {
      const entries = await api<InterestChange[]>(`/interests/${topicId}/history`)
      if (current === request.current) setChanges(entries)
    } catch (failure) {
      if (current === request.current) setError(errorText(failure))
    }
  }, [topicId])

  useEffect(() => {
    if (open) void load()
    return () => { request.current++ }
  }, [open, version, load])

  return <details className="interest-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>История изменений</summary>
    {open && <div className="interest-history">
      {!changes && !error && <p className="muted" role="status">Загружаем историю…</p>}
      {error && <p className="notice error" role="alert">{error} <button type="button" className="text-button" onClick={load}>Повторить загрузку</button></p>}
      {changes?.length === 0 && <p className="muted">Изменений пока нет.</p>}
      {changes?.map(change => <article key={change.version} className="interest-change">
        <div className="message-heading"><strong>{labels[change.kind]}</strong>
          <time dateTime={change.changed_at}>{dateTime.format(new Date(change.changed_at))}</time></div>
        <div className="interest-change-values">
          <div><h3>До изменения</h3><HistoryValue snapshot={change.previous} /></div>
          <div><h3>После изменения</h3><HistoryValue snapshot={change.current} /></div>
        </div>
      </article>)}
    </div>}
  </details>
}

function HistoryValue({ snapshot }: { snapshot: TopicSnapshot | InterestValues | null }) {
  if (!snapshot) return <p className="muted">Нет записи</p>
  if ('name' in snapshot) return <>
    <p>{snapshot.name}</p>
    <p className="help">Родитель: {snapshot.parent_removed ? 'удалённая область' : snapshot.parent_name ?? 'нет'}</p>
  </>
  return <><p>{statusLabels[snapshot.status]}</p>
    {snapshot.motives.length > 0 && <p className="help">Мотивы: {snapshot.motives.join(', ')}</p>}
    {snapshot.note && <p className="interest-note">{snapshot.note}</p>}
  </>
}
