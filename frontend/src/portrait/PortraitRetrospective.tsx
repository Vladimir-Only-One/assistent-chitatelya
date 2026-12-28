import { useEffect, useState } from 'react'
import { DateField } from '../components/DateField'

import { api, dateTime, errorText } from '../api'
import type { Topic } from '../interests/types'
import { PortraitValues, SourceValue } from './PortraitHistory'
import { type Change, linkLabels, shortText, type Snapshot } from './types'

const actions: Record<Change['action'], string> = {
  created: 'Элемент добавлен', edited: 'Элемент изменён', reviewed: 'Гипотеза рассмотрена',
  link_added: 'Связь добавлена', link_removed: 'Связь удалена', related_deleted: 'Связанный элемент удалён',
  interview_source_removed: 'Источник интервью удалён',
}
interface Event { at: string; action: Change['action']; items: { id: string; version: number }[] }
interface HistoricalItem { id: string; version: number; changed_at: string; value: Snapshot }
interface State { at: string; items: HistoricalItem[]; complete: boolean }
interface Events { events: Event[]; total: number; complete: boolean }

function localDate(iso: string) {
  const date = new Date(iso)
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000)
  return local.toISOString().slice(0, 19)
}

function Values({ value, topics, items = [], itemId, onSelect }: {
  value: Snapshot; topics: Topic[]; items?: HistoricalItem[]; itemId?: string; onSelect?: (id: string) => void
}) {
  return <div className="portrait-values">
    <PortraitValues value={value} topics={topics} />
    {value.sources.map(source => <details className="portrait-source" key={source.id}>
      <summary>Основание · {source.occurred_on}</summary><SourceValue source={source} />
    </details>)}
    {value.links.map(link => {
      const other = items.find(item => item.id === (link.from_id === itemId ? link.to_id : link.from_id))
      return <p className="help" key={link.id}>Связь · {linkLabels[link.kind]}{' '}
        {other && onSelect ? <button type="button" onClick={() => onSelect(other.id)}>{shortText(other.value.content)}</button> : other ? shortText(other.value.content) : ''}</p>
    })}
    {value.redacted_links && <p className="help">Ссылка на удалённый элемент очищена.</p>}
  </div>
}

export function PortraitRetrospective({ topics, onClose }: { topics: Topic[]; onClose: () => void }) {
  const [action, setAction] = useState('')
  const [offset, setOffset] = useState(0)
  const [events, setEvents] = useState<Events>()
  const [at, setAt] = useState('')
  const [input, setInput] = useState('')
  const [state, setState] = useState<State>()
  const [selected, setSelected] = useState<string>()
  const [versions, setVersions] = useState<Change[]>()
  const [error, setError] = useState('')
  const [stateError, setStateError] = useState('')
  const [itemError, setItemError] = useState('')
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const focus = () => setRefresh(n => n + 1)
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [])
  useEffect(() => {
    let active = true
    setEvents(undefined); setError('')
    const params = new URLSearchParams({ offset: String(offset), limit: '50' })
    if (action) params.set('action', action)
    api<Events>('/portrait/retrospective/events?' + params).then(data => { if (active) setEvents(data) })
      .catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [action, offset, refresh])
  useEffect(() => {
    let active = true
    setState(undefined); setStateError(''); setSelected(undefined); setVersions(undefined)
    if (at) api<State>('/portrait/retrospective/state?' + new URLSearchParams({ at }))
      .then(data => { if (active) setState(data) }).catch(e => { if (active) setStateError(errorText(e)) })
    return () => { active = false }
  }, [at, refresh])
  useEffect(() => {
    let active = true
    setVersions(undefined); setItemError('')
    if (selected) api<Change[]>('/portrait/retrospective/items/' + selected)
      .then(data => { if (active) setVersions(data) }).catch(e => { if (active) setItemError(errorText(e)) })
    return () => { active = false }
  }, [selected, refresh])

  function choose(iso: string) { setAt(iso); setInput(localDate(iso)); setSelected(undefined) }
  function chooseDate() {
    const date = new Date(input)
    if (!input || Number.isNaN(date.getTime()) || date.getTime() > Date.now()) {
      setStateError('Укажите существующие дату и время не в будущем.'); return
    }
    choose(date.toISOString())
  }
  const item = state?.items.find(row => row.id === selected)
  return <section className="panel portrait-panel" aria-label="История портрета">
    <div className="panel-heading"><h2>История портрета</h2>
      <button type="button" className="button" onClick={onClose}>Вернуться к текущему портрету</button></div>
    <p>История показывает сохранённые представления ассистента. Удалённые сведения недоступны.</p>
    <label>Тип события <select value={action} onChange={e => { setAction(e.target.value); setOffset(0) }}>
      <option value="">Все события</option>{Object.entries(actions).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    {error && <p role="alert">{error} <button type="button" onClick={() => setRefresh(n => n+1)}>Повторить загрузку</button></p>}
    {!events && !error && <p role="status">Загружаем события…</p>}
    {events && <>
      {!events.complete && <p role="status">Часть истории недоступна после удаления данных. Срезы могут быть неполными.</p>}
      {!events.total && <p>Событий по выбранным условиям нет.</p>}
      <ul className="portrait-results" aria-label="События портрета">{events.events.map((event, index) => <li key={event.at + index}>
        <button type="button" className="dialog-link" aria-pressed={at === event.at} onClick={() => choose(event.at)}>
          {dateTime.format(new Date(event.at))} · {actions[event.action]} · версия {event.items[0]?.version}</button></li>)}</ul>
      <div className="interest-actions"><button type="button" disabled={!offset} onClick={() => setOffset(n => Math.max(0, n-50))}>Новее</button>
        <button type="button" disabled={offset + 50 >= events.total} onClick={() => setOffset(n => n+50)}>Раньше</button></div>
    </>}
    <form onSubmit={e => { e.preventDefault(); chooseDate() }}>
      <DateField label="Дата и время состояния" type="datetime-local" value={input} onChange={setInput} required />
      <button type="submit">Показать состояние</button>
    </form>
    {stateError && <p role="alert">{stateError} <button type="button" onClick={() => setRefresh(n => n+1)}>Повторить загрузку</button></p>}
    {at && !state && !stateError && <p role="status">Загружаем состояние…</p>}
    {state && <section className="portrait-section" aria-label="Историческая версия">
      <h3>Историческая версия · {dateTime.format(new Date(state.at))}</h3>
      {!state.complete && <p>Часть данных истории недоступна. Показываем только восстановимые записи.</p>}
      {!state.items.length && <p>На выбранный момент доступных записей нет.</p>}
      {state.items.map(row => <article className="portrait-section" key={row.id}>
        <Values value={row.value} topics={topics} items={state.items} itemId={row.id} onSelect={setSelected} />
        <button type="button" onClick={() => setSelected(row.id)}>Версии элемента</button>
      </article>)}
      {item && <section className="portrait-section"><h3>Версии элемента</h3>
        <p>{item.value.content}</p>
        {itemError && <p role="alert">{itemError} <button type="button" onClick={() => setRefresh(n => n+1)}>Повторить загрузку</button></p>}
        {!versions && !itemError && <p role="status">Загружаем версии…</p>}
        {versions?.map(row => <article className="portrait-section" key={row.version}>
          <h4>Версия {row.version} · {actions[row.action]}</h4><time dateTime={row.changed_at}>{dateTime.format(new Date(row.changed_at))}</time>
          {row.reason && <p>Причина · {row.reason}</p>}
          <h4>До изменения</h4>{row.previous ? <Values value={row.previous} topics={topics} /> : <p>Нет записи.</p>}
          <h4>После изменения</h4><Values value={row.current} topics={topics} />
        </article>)}
        <button type="button" onClick={() => setSelected(undefined)}>Закрыть версии</button>
      </section>}
    </section>}
  </section>
}
