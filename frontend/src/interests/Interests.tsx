import { type CSSProperties, useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { api, errorText } from '../api'
import { TopicCreator, TopicEditor } from './TopicForms'
import { orderTopics, statusLabels, type Topic } from './types'
import './interests.css'

export function Interests({ initial }: { initial?: string } = {}) {
  const [topics, setTopics] = useState<Topic[]>()
  const [selectedId, setSelectedId] = useState<string | undefined>(initial)
  const [newUnder, setNewUnder] = useState<string>()
  const [search, setSearch] = useState('')
  const [loadError, setLoadError] = useState('')
  const [notice, setNotice] = useState('')
  const request = useRef(0)

  const reload = useCallback(async () => {
    const current = ++request.current
    setLoadError('')
    try {
      const entries = await api<Topic[]>('/interests')
      if (current === request.current) setTopics(entries)
      return entries
    } catch (failure) {
      if (current === request.current) setLoadError(errorText(failure))
    }
  }, [])

  useEffect(() => {
    void reload()
    return () => { request.current++ }
  }, [reload])

  function select(id: string) {
    setSelectedId(id)
    setNewUnder(undefined)
    setNotice('')
  }

  function openExisting(id: string) {
    setSearch('')
    select(id)
    void reload()
  }

  function update(topic: Topic) {
    request.current++
    setTopics(previous => [...(previous ?? []).filter(entry => entry.id !== topic.id), topic])
    void reload()
  }

  function added(topic: Topic) {
    update(topic)
    select(topic.id)
    setSearch('')
    setNotice('Тема добавлена.')
  }

  function removed(id: string) {
    request.current++
    setTopics(previous => previous?.filter(topic => topic.id !== id))
    setSelectedId(current => current === id ? undefined : current)
    setNotice('Личная тема удалена.')
    void reload()
  }

  const rows = useMemo(() => orderTopics(topics ?? []), [topics])
  const query = search.trim().toLocaleLowerCase('ru')
  const visible = rows.filter(({ topic }) => topic.name.toLocaleLowerCase('ru').includes(query))
  const active = topics?.find(topic => topic.id === selectedId)

  return <section className="workspace interests-workspace" aria-label="Карта интересов">
    <aside className="dialog-list interests-list">
      <div className="interests-filters">
        <div className="panel-heading"><h2>Темы</h2><button className="button primary compact" onClick={() => setNewUnder('')}>Новая тема</button></div>
        <label htmlFor="interest-search" className="help">Поиск по названию</label>
        <input id="interest-search" type="search" value={search} onChange={event => setSearch(event.target.value)} />
      </div>
      <div className="interests-results">
      {!topics && !loadError && <p className="muted" role="status">Загружаем темы…</p>}
      {loadError && <p className="notice error" role="alert">{loadError} <button className="text-button" onClick={reload}>Повторить загрузку</button></p>}
      {topics && !visible.length && <p className="muted">{query ? 'Темы не найдены.' : 'Тем пока нет.'}</p>}
      <ul className="interest-topics" aria-label="Список тем">
        {visible.map(({ topic, depth }) => <li key={topic.id} style={{ '--topic-depth': Math.min(depth, 5) } as CSSProperties}>
          <button className="dialog-link" aria-pressed={selectedId === topic.id && newUnder === undefined} onClick={() => select(topic.id)}>
            <span>{topic.name}</span><small>{statusLabels[topic.preference?.status ?? 'unexplored']}</small>
          </button>
        </li>)}
      </ul>
      </div>
    </aside>
    <div className={`interests-main${newUnder === undefined && !active && !notice ? ' is-empty' : ''}`}>
      {notice && <p className="interest-saved" role="status">{notice}</p>}
      {newUnder !== undefined ? <TopicCreator key={newUnder} rows={rows} initialParent={newUnder} onSave={added}
        onCancel={() => setNewUnder(undefined)} onOpen={openExisting} /> : active ?
        <TopicEditor key={active.id} topic={active} rows={rows} onSave={update} onDelete={removed}
          onAddChild={setNewUnder} onOpen={openExisting} reload={reload} /> :
        <div className="panel empty"><h2>Карта интересов</h2><p>Выберите тему, чтобы указать своё отношение, или добавьте новую.</p></div>}
    </div>
  </section>
}
