import { useCallback, useEffect, useRef, useState } from 'react'

import { api, errorText } from '../api'
import type { Topic } from '../interests/types'
import { PortraitDetail } from './PortraitDetail'
import { PortraitForm } from './PortraitForm'
import { PortraitRetrospective } from './PortraitRetrospective'
import { actualityLabels, confirmationLabels, type Item, kindLabels, originLabels, shortText, type Summary } from './types'
import './portrait.css'

export function Portrait({ initial }: { initial?: string } = {}) {
  const [items, setItems] = useState<Summary[]>()
  const [topics, setTopics] = useState<Topic[]>([])
  const [selected, setSelected] = useState<string | undefined>(initial)
  const [detail, setDetail] = useState<Item>()
  const [mode, setMode] = useState<'view' | 'create' | 'edit'>('view')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const [actuality, setActuality] = useState('')
  const [query, setQuery] = useState('')
  const [all, setAll] = useState(false)
  const [listError, setListError] = useState('')
  const [detailError, setDetailError] = useState('')
  const [notice, setNotice] = useState('')
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState('')
  const [retrospective, setRetrospective] = useState(false)
  const listRequest = useRef(0)
  const detailRequest = useRef(0)

  const loadList = useCallback(async () => {
    const request = ++listRequest.current
    setListError('')
    try {
      const entries = await api<Summary[]>('/portrait?view=all')
      if (request === listRequest.current) setItems(entries)
    } catch (error) { if (request === listRequest.current) setListError(errorText(error)) }
  }, [])

  const loadDetail = useCallback(async (id: string) => {
    const request = ++detailRequest.current
    setDetailError('')
    try {
      const item = await api<Item>(`/portrait/${id}`)
      if (request === detailRequest.current) setDetail(item)
    } catch (error) { if (request === detailRequest.current) setDetailError(errorText(error)) }
  }, [])

  useEffect(() => { if (initial) void loadDetail(initial) }, [initial, loadDetail])

  useEffect(() => {
    let active = true
    void loadList()
    api<Topic[]>('/interests').then(entries => { if (active) setTopics(entries) }).catch(() => undefined)
    return () => { active = false; listRequest.current++; detailRequest.current++ }
  }, [loadList])

  function open(id: string) {
    setSelected(id)
    setDetail(undefined)
    setMode('view')
    setNotice('')
    void loadDetail(id)
  }

  function saved(item: Item, message: string) {
    setSelected(item.id)
    setDetail(item)
    setMode('view')
    setNotice(message)
    setItems(rows => [item, ...(rows ?? []).filter(row => row.id !== item.id)])
    void loadList()
    void loadDetail(item.id)
  }

  function removed() {
    detailRequest.current++
    setItems(rows => rows?.filter(row => row.id !== selected))
    setSelected(undefined)
    setDetail(undefined)
    setNotice('Элемент портрета удалён.')
    void loadList()
  }

  async function download() {
    setExporting(true)
    setExportError('')
    try {
      const data = await api<object>('/portrait/export')
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = 'portrait.json'
      anchor.click()
      setTimeout(() => URL.revokeObjectURL(url), 0)
      setNotice('JSON подготовлен.')
    } catch (error) { setExportError(errorText(error)) }
    finally { setExporting(false) }
  }

  const term = query.trim().toLocaleLowerCase('ru')
  const visible = items?.filter(row => (all || row.active) && (!kind || row.kind === kind)
    && (!status || row.confirmation === status) && (!actuality || row.actuality === actuality)
    && (!term || [row.content, row.arguments, row.conditions].some(text => text?.toLocaleLowerCase('ru').includes(term))))

  if (retrospective) return <PortraitRetrospective topics={topics} onClose={() => {
    setRetrospective(false); setDetail(undefined); void loadList()
    if (selected) void loadDetail(selected)
  }} />

  return <section className={`workspace portrait-workspace${mode === 'view' && !selected && !notice ? ' is-unselected' : ''}`} aria-label="Мой портрет">
    <aside className="dialog-list portrait-list">
      <div className="portrait-list-actions">
      <div className="panel-heading"><h2>Элементы</h2><button className="button primary compact" onClick={() => { setMode('create'); setNotice('') }}>Новый элемент</button></div>
      <button type="button" className="button" onClick={() => { setMode('view'); setRetrospective(true) }}>История портрета</button>
      </div>
      <div className="portrait-list-filters">
      <label>Поиск по тексту<input type="search" value={query} onChange={event => setQuery(event.target.value)} maxLength={120} /></label>
      <label>Тип элемента<select aria-label="Тип элемента" value={kind} onChange={event => setKind(event.target.value)}>
        <option value="">Все типы</option>
        {Object.entries(kindLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
      </select></label>
      <label>Статус подтверждения<select aria-label="Статус подтверждения" value={status} onChange={event => { setStatus(event.target.value); if (event.target.value === 'rejected') setAll(true) }}>
        <option value="">Все статусы</option>
        {Object.entries(confirmationLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
      </select></label>
      <label>Фильтр актуальности<select aria-label="Фильтр актуальности" value={actuality} onChange={event => { setActuality(event.target.value); if (event.target.value && event.target.value !== 'current') setAll(true) }}>
        <option value="">Любая актуальность</option>
        {Object.entries(actualityLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
      </select></label>
      <label className="checkbox"><input type="checkbox" checked={all} onChange={event => setAll(event.target.checked)} /> Показывать записи вне актуального портрета</label>
      {!items && !listError && <p className="help" role="status">Загружаем портрет…</p>}
      {listError && <p className="notice error" role="alert">{listError} <button type="button" className="text-button" onClick={loadList}>Повторить загрузку</button></p>}
      {items?.length === 0 && <p className="muted">Портрет пока пуст. Добавьте первый элемент.</p>}
      {items?.length && visible?.length === 0 ? <p className="muted">По выбранным условиям записей нет.</p> : null}
      <ul className="portrait-results" aria-label="Список элементов портрета">
        {visible?.map(item => <li key={item.id}><button className="dialog-link" aria-pressed={selected === item.id && mode !== 'create'} onClick={() => open(item.id)}>
          <span>{shortText(item.content)}</span><small>{kindLabels[item.kind]} · {originLabels[item.origin]}{item.origin === 'hypothesis' && ` · ${confirmationLabels[item.confirmation]}`}</small>
        </button></li>)}
      </ul>
      <button className="button compact" type="button" onClick={download} disabled={exporting}>{exporting ? 'Готовим JSON…' : 'Экспорт портрета в JSON'}</button>
      {exportError && <p className="notice error" role="alert">{exportError}</p>}
      </div>
    </aside>
    <div className="interests-main portrait-main">
      {notice && <p role="status" className="interest-saved">{notice}</p>}
      {mode === 'create' && <PortraitForm onSaved={item => saved(item, 'Элемент добавлен.')} onCancel={() => setMode('view')} />}
      {mode === 'edit' && detail && <PortraitForm key={detail.id} item={detail} onSaved={item => saved(item, 'Изменения сохранены.')} onCancel={() => setMode('view')} />}
      {mode === 'view' && detail && <PortraitDetail key={detail.id} item={detail} topics={topics} items={items ?? []}
        onOpen={open} onEdit={() => { setNotice(''); setMode('edit') }} onSave={saved} onDelete={removed}
        reload={() => { void loadList(); void loadDetail(detail.id) }} />}
      {mode === 'view' && !detail && selected && !detailError && <p role="status" className="panel muted">Загружаем элемент…</p>}
      {detailError && mode === 'view' && <p role="alert" className="notice error">{detailError} {selected &&
        <button type="button" className="text-button" onClick={() => loadDetail(selected)}>Повторить загрузку</button>}</p>}
      {mode === 'view' && !selected && <div className="panel empty"><h2>Мой портрет</h2><p>Добавьте позицию, наблюдение или открытый вопрос и укажите, откуда взялось это сведение.</p></div>}
    </div>
  </section>
}
