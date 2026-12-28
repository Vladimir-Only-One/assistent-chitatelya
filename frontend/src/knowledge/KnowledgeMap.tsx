import { useEffect, useState } from 'react'
import { api, errorText } from '../api'
import { edgeLabels, nodeLabels, sourceLabels, statusLabels, type Edge, type EdgeKind, type Group, type Impact,
  type Item, type KnowledgeSource, type Node, type NodeKind, type SourceType, type Status } from './types'
import './knowledge.css'

const label = (item: Item) => 'name' in item ? item.name : `${item.from_name} · ${edgeLabels[item.kind]} · ${item.to_name}`

export function KnowledgeMap({ openSource, initial }: { openSource: (source: KnowledgeSource) => void;
  initial?: { group: Group; id: string } }) {
  const [group, setGroup] = useState<Group>(initial?.group ?? 'nodes')
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const [sourceType, setSourceType] = useState('')
  const [rows, setRows] = useState<Item[]>([])
  const [nodes, setNodes] = useState<Node[]>([])
  const [selected, setSelected] = useState<string | undefined>(initial?.id)
  const [detail, setDetail] = useState<Item>()
  const [editing, setEditing] = useState(false)
  const [creating, setCreating] = useState(false)
  const [impact, setImpact] = useState<Impact>()
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const [deletingSource, setDeletingSource] = useState<string>()
  const [linkStart, setLinkStart] = useState<string>()

  useEffect(() => {
    let active = true
    const timer = setTimeout(() => {
      setLoading(true); setError('')
      const params = new URLSearchParams()
      for (const [key, value] of Object.entries({ query, kind, status, source_type: sourceType })) if (value) params.set(key, value)
      Promise.all([api<Item[]>(`/knowledge/${group}?${params}`), api<Node[]>('/knowledge/nodes')])
        .then(([items, all]) => { if (active) { setRows(items); setNodes(all) } })
        .catch(e => { if (active) setError(errorText(e)) })
        .finally(() => { if (active) setLoading(false) })
    }, 180)
    return () => { active = false; clearTimeout(timer) }
  }, [group, query, kind, status, sourceType, revision])

  useEffect(() => {
    let active = true
    if (!selected) { setDetail(undefined); return }
    api<Item>(`/knowledge/${group}/${selected}`).then(value => { if (active) setDetail(value) })
      .catch(e => { if (active) setError(errorText(e)) })
    return () => { active = false }
  }, [group, selected, revision])

  function choose(next: Group) {
    setGroup(next); setKind(''); setSelected(undefined); setDetail(undefined)
    setCreating(false); setEditing(false); setImpact(undefined); setDeletingSource(undefined); setLinkStart(undefined)
  }
  function select(id: string) {
    setSelected(id); setDetail(undefined); setCreating(false); setEditing(false); setImpact(undefined); setDeletingSource(undefined)
  }
  async function run(action: () => Promise<void>) {
    setBusy(true); setError('')
    try { await action() } catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  function updated(item: Item) {
    setDetail(item); setSelected(item.id); setCreating(false); setEditing(false); setImpact(undefined)
    setRevision(v => v + 1)
  }
  function removed() {
    setSelected(undefined); setDetail(undefined); setImpact(undefined); setRevision(v => v + 1)
  }
  return <section className="knowledge">
    <h2>Карта знаний</h2>
    <p>Понятия, вопросы и связи проверяются вручную. Черновики требуют подтверждения и доступного источника.</p>
    {error && <p role="alert">{error}</p>}
    <div className="knowledge-layout">
      <aside>
        <div className="knowledge-tabs">
          <button aria-pressed={group === 'nodes'} onClick={() => choose('nodes')}>Понятия и вопросы</button>
          <button aria-pressed={group === 'edges'} onClick={() => choose('edges')}>Связи</button>
        </div>
        <div className="knowledge-form">
          <label>Поиск<input value={query} maxLength={200} onChange={e => setQuery(e.target.value)} /></label>
          <label>Тип<select value={kind} onChange={e => setKind(e.target.value)}><option value="">Все типы</option>
            {Object.entries(group === 'nodes' ? nodeLabels : edgeLabels).map(([v, n]) => <option key={v} value={v}>{n}</option>)}
          </select></label>
          <label>Статус<select value={status} onChange={e => setStatus(e.target.value)}><option value="">Все статусы</option>
            {Object.entries(statusLabels).map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
          <label>Источник<select value={sourceType} onChange={e => setSourceType(e.target.value)}><option value="">Все источники</option>
            {Object.entries(sourceLabels).map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
          <button onClick={() => { setCreating(true); setEditing(false); setSelected(undefined); setDetail(undefined); setImpact(undefined) }}>
            {group === 'nodes' ? 'Создать элемент' : 'Создать связь'}</button>
        </div>
        {loading ? <p role="status">Загрузка карты…</p> : !rows.length ? <p>По выбранным условиям записей нет.</p> :
          <ul className="knowledge-list">{rows.map(item => <li key={item.id}>
            <button aria-pressed={selected === item.id} onClick={() => select(item.id)}>
              {label(item)} · {statusLabels[item.status]}
            </button></li>)}</ul>}
      </aside>
      <article className="knowledge-card">
        {(creating || editing) && <ItemForm key={creating ? `new-${group}` : detail?.id} group={group} initialFrom={linkStart}
          item={editing ? detail : undefined} nodes={nodes} busy={busy} cancel={() => { setCreating(false); setEditing(false) }}
          save={values => void run(async () => {
            const path = `/knowledge/${group}${editing && detail ? `/${detail.id}` : ''}`
            updated(await api<Item>(path, { method: editing ? 'PATCH' : 'POST',
              body: { ...values, ...(editing && detail ? { version: detail.version } : {}) } }))
          })} />}
        {!creating && !editing && detail && <>
          <h3>{label(detail)}</h3>
          <p>{statusLabels[detail.status]} · версия {detail.version}</p>
          <p>{'name' in detail ? detail.description || 'Описание отсутствует.' : detail.explanation}</p>
          <div className="knowledge-actions">
            <button onClick={() => setEditing(true)}>Редактировать</button>
            <button disabled={busy || detail.status === 'confirmed'} onClick={() => void run(async () => {
              updated(await api<Item>(`/knowledge/${group}/${detail.id}/confirm`, { method: 'POST', body: { version: detail.version } }))
            })}>Подтвердить</button>
            <button disabled={busy} onClick={() => void run(async () => {
              setImpact(await api<Impact>(`/knowledge/${group}/${detail.id}/deletion`))
            })}>Удалить</button>
          </div>
          {impact && <div role="alert" className="knowledge-warning">
            <p>Удалить элемент? Затронутые связи будут удалены вместе с ним. Источники останутся в библиотеке.</p>
            {!!impact.edges.length && <ul>{impact.edges.map(edge => <li key={edge.id}>
              {edge.from_name} · {edgeLabels[edge.kind]} · {edge.to_name}</li>)}</ul>}
            <p>Привязок к источникам · {impact.source_count}</p>
            <button disabled={busy} onClick={() => void run(async () => {
              await api<void>(`/knowledge/${group}/${detail.id}?version=${impact.version}&impact=${impact.impact}&confirmed=true`, { method: 'DELETE' })
              removed()
            })}>Подтвердить удаление</button> <button onClick={() => setImpact(undefined)}>Отмена</button>
          </div>}
          {'edges' in detail && <section><h4>Связанные элементы</h4>
            {!detail.edges?.length ? <p>Связей нет.</p> : <ul>{detail.edges.map(edge => <li key={edge.id}>
              <button onClick={() => { choose('edges'); setSelected(edge.id) }}>
                {edge.from_name} · {edgeLabels[edge.kind]} · {edge.to_name} · {statusLabels[edge.status]}
              </button></li>)}</ul>}
            <button onClick={() => { const id = detail.id; choose('edges'); setLinkStart(id); setCreating(true) }}>Добавить связь</button>
          </section>}
          {!('name' in detail) && <section><h4>Элементы связи</h4>
            {[{ id: detail.from_id, name: detail.from_name }, { id: detail.to_id, name: detail.to_name }].map(node =>
              <button key={node.id} onClick={() => { choose('nodes'); setSelected(node.id) }}>{node.name}</button>)}
          </section>}
          <section><h4>Источники</h4>
            {!detail.sources?.length ? <p>Источники не привязаны.</p> : <ul>{detail.sources.map(src => <li key={src.id}>
              <strong>{sourceLabels[src.source_type]} · {src.title}</strong><p>{src.text}</p>
              <button onClick={() => openSource(src)}>Открыть источник</button>
              {deletingSource === src.id ? <> <button disabled={busy} onClick={() => void run(async () => {
                updated(await api<Item>(`/knowledge/${group}/${detail.id}/sources/${src.id}?version=${detail.version}&confirmed=true`, { method: 'DELETE' }))
                setDeletingSource(undefined)
              })}>Подтвердить удаление источника</button> <button onClick={() => setDeletingSource(undefined)}>Отмена</button></> :
                <button onClick={() => setDeletingSource(src.id)}>Отвязать источник</button>}
            </li>)}</ul>}
            <SourcePicker disabled={busy} add={src => void run(async () => {
              updated(await api<Item>(`/knowledge/${group}/${detail.id}/sources`, { method: 'POST',
                body: { version: detail.version, source_type: src.source_type, source_id: src.source_id } }))
            })} />
          </section>
        </>}
        {!creating && !editing && !detail && <p>Выберите запись или создайте новую.</p>}
      </article>
    </div>
  </section>
}

function ItemForm({ group, item, nodes, busy, save, cancel, initialFrom }: {
  group: Group; item?: Item; nodes: Node[]; busy: boolean; save: (values: object) => void; cancel: () => void; initialFrom?: string
}) {
  const node = item && 'name' in item ? item : undefined
  const edge = item && !('name' in item) ? item : undefined
  const [nodeKind, setNodeKind] = useState<NodeKind>(node?.kind ?? 'concept')
  const [edgeKind, setEdgeKind] = useState<EdgeKind>(edge?.kind ?? 'relates')
  const [name, setName] = useState(node?.name ?? '')
  const [description, setDescription] = useState(node?.description ?? '')
  const [from, setFrom] = useState(edge?.from_id ?? initialFrom ?? '')
  const [to, setTo] = useState(edge?.to_id ?? '')
  const [explanation, setExplanation] = useState(edge?.explanation ?? '')
  return <form className="knowledge-form" onSubmit={e => {
    e.preventDefault()
    save(group === 'nodes' ? { kind: nodeKind, name, description } : { from_id: from, to_id: to, kind: edgeKind, explanation })
  }}>
    <h3>{item ? 'Редактирование' : group === 'nodes' ? 'Новый элемент' : 'Новая связь'}</h3>
    {group === 'nodes' ? <>
      <label>Тип элемента<select value={nodeKind} onChange={e => setNodeKind(e.target.value as NodeKind)}>
        {Object.entries(nodeLabels).map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
      <label>Название<input required maxLength={200} value={name} onChange={e => setName(e.target.value)} /></label>
      <label>Описание<textarea maxLength={2000} value={description} onChange={e => setDescription(e.target.value)} /></label>
    </> : <>
      <label>Откуда<select required value={from} onChange={e => setFrom(e.target.value)}><option value="">Выберите элемент</option>
        {nodes.map(n => <option key={n.id} value={n.id}>{n.name}</option>)}</select></label>
      <label>Куда<select required value={to} onChange={e => setTo(e.target.value)}><option value="">Выберите элемент</option>
        {nodes.map(n => <option key={n.id} value={n.id}>{n.name}</option>)}</select></label>
      <label>Тип связи<select value={edgeKind} onChange={e => setEdgeKind(e.target.value as EdgeKind)}>
        {Object.entries(edgeLabels).map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
      <label>Пояснение<textarea required maxLength={2000} value={explanation} onChange={e => setExplanation(e.target.value)} /></label>
    </>}
    <div className="knowledge-actions">
      <button disabled={busy}>Сохранить черновик</button><button type="button" onClick={cancel}>Отмена</button>
    </div>
  </form>
}

function SourcePicker({ add, disabled }: { add: (source: KnowledgeSource) => void; disabled: boolean }) {
  const [query, setQuery] = useState('')
  const [type, setType] = useState<SourceType | ''>('')
  const [rows, setRows] = useState<KnowledgeSource[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    const timer = setTimeout(() => {
      setLoading(true); setError('')
      const params = new URLSearchParams({ query, ...(type ? { source_type: type } : {}) })
      api<KnowledgeSource[]>(`/knowledge/sources?${params}`).then(value => { if (active) setRows(value) })
        .catch(e => { if (active) setError(errorText(e)) }).finally(() => { if (active) setLoading(false) })
    }, 180)
    return () => { active = false; clearTimeout(timer) }
  }, [query, type])
  return <details><summary>Добавить источник</summary>
    <div className="knowledge-form">
      <label>Поиск источника<input value={query} maxLength={200} onChange={e => setQuery(e.target.value)} /></label>
      <label>Тип источника<select value={type} onChange={e => setType(e.target.value as SourceType | '')}>
        <option value="">Все источники</option>{Object.entries(sourceLabels).map(([v, n]) => <option key={v} value={v}>{n}</option>)}
      </select></label>
    </div>
    {error && <p role="alert">{error}</p>}
    {loading ? <p>Загрузка источников…</p> : !rows.length ? <p>Источников нет.</p> :
      <ul>{rows.map(src => <li key={`${src.source_type}-${src.source_id}`}>
        {sourceLabels[src.source_type]} · {src.title}<p>{src.text}</p>
        <button disabled={disabled} onClick={() => add(src)}>Привязать</button>
      </li>)}</ul>}
  </details>
}
