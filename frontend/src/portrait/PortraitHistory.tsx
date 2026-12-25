import { useEffect, useRef, useState } from 'react'

import { api, dateTime, errorText } from '../api'
import type { Topic } from '../interests/types'
import { actualityLabels, type Change, confirmationLabels, type Fields, kindLabels, linkLabels, originLabels, type Snapshot, type Source } from './types'

const actionLabels = {
  created: 'Элемент добавлен', edited: 'Элемент изменён', reviewed: 'Гипотеза рассмотрена',
  link_added: 'Связь добавлена', link_removed: 'Связь удалена', related_deleted: 'Связанный элемент удалён',
  interview_source_removed: 'Удалён источник из интервью',
}

export function SourceValue({ source }: { source: Source }) {
  return <div className="portrait-text">
    <p className="help">{source.kind === 'manual' ? 'Ручная заметка' : 'Выбранная реплика'} · <time dateTime={source.occurred_on}>{source.occurred_on}</time></p>
    <p>{source.kind === 'manual' ? source.text : source.excerpt ?? (source.message_id ? 'Ссылка на исходное сообщение' : 'Исходная реплика недоступна')}</p>
  </div>
}

export function PortraitValues({ value, topics }: {
  value: Fields & Pick<Snapshot, 'confirmation' | 'reviewed_at' | 'sources'>; topics: Topic[]
}) {
  const topic = topics.find(row => row.id === value.topic_id)
  return <div className="portrait-values">
    <p className="help">{kindLabels[value.kind]} · {originLabels[value.origin]} · {actualityLabels[value.actuality]}</p>
    <p className="portrait-text">{value.content}</p>
    {value.origin === 'hypothesis' && <p className={`portrait-flag ${value.confirmation}`}>{confirmationLabels[value.confirmation]}</p>}
    {value.reviewed_at && <p className="help">Решение: <time dateTime={value.reviewed_at}>{dateTime.format(new Date(value.reviewed_at))}</time></p>}
    {(value.valid_from || value.valid_until || value.kind === 'life_context') &&
      <p className="help">Период: {value.valid_from ?? 'начало неизвестно'} — {value.valid_until ?? 'окончание неизвестно'}</p>}
    {value.arguments && <p className="portrait-text"><strong>Аргументы.</strong> {value.arguments}</p>}
    {value.conditions && <p className="portrait-text"><strong>Условия.</strong> {value.conditions}</p>}
    {value.topic_id && <p className="help">Тема карты интересов: {topic?.name ?? 'недоступна'}</p>}
  </div>
}

export function PortraitHistory({ itemId, version, topics }: { itemId: string; version: number; topics: Topic[] }) {
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<Change[]>()
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const request = useRef(0)
  useEffect(() => {
    if (!open) return
    const current = ++request.current
    setRows(undefined)
    setError('')
    api<Change[]>(`/portrait/${itemId}/history`).then(history => { if (current === request.current) setRows(history) })
      .catch(failure => { if (current === request.current) setError(errorText(failure)) })
    return () => { request.current++ }
  }, [open, itemId, retry, version])

  return <details className="interest-details" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>История портрета</summary>
    {open && <div className="interest-history">
      {!rows && !error && <p role="status" className="muted">Загружаем историю…</p>}
      {error && <p role="alert" className="notice error">{error} <button type="button" className="text-button" onClick={() => setRetry(value => value + 1)}>Повторить загрузку</button></p>}
      {rows?.map(row => <article className="interest-change" key={row.version}>
        <div className="message-heading"><strong>{actionLabels[row.action]} · версия {row.version}</strong>
          <time dateTime={row.changed_at}>{dateTime.format(new Date(row.changed_at))}</time></div>
        <p className="help">Автор изменения: владелец портрета</p>
        {row.reason && <p className="portrait-text"><strong>Причина.</strong> {row.reason}</p>}
        <div className="interest-change-values">
          <div><h3>До изменения</h3>{row.previous ? <Version value={row.previous} topics={topics} /> : <p className="muted">Нет записи</p>}</div>
          <div><h3>После изменения</h3><Version value={row.current} topics={topics} /></div>
        </div>
      </article>)}
    </div>}
  </details>
}

function Version({ value, topics }: { value: Snapshot; topics: Topic[] }) {
  return <div className="portrait-values">
    <PortraitValues value={value} topics={topics} />
    {value.sources.map(source => <SourceValue key={source.id} source={source} />)}
    {value.links.length > 0 && <p className="help">Связи: {value.links.map(link => linkLabels[link.kind]).join(', ')}</p>}
    {value.redacted_links && <p className="help">Ссылка на удалённый элемент очищена.</p>}
  </div>
}
