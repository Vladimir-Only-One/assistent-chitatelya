import { type FormEvent, useState } from 'react'

import { api, ApiError, dateTime, errorText } from '../api'
import type { Topic } from '../interests/types'
import { PortraitHistory, PortraitValues, SourceValue } from './PortraitHistory'
import { type Confirmation, type Item, type LinkKind, linkLabels, shortText, type Summary } from './types'

export function PortraitDetail({ item, topics, items, onOpen, onEdit, onSave, onDelete, reload }: {
  item: Item; topics: Topic[]; items: Summary[]; onOpen: (id: string) => void; onEdit: () => void;
  onSave: (item: Item, message: string) => void; onDelete: () => void; reload: () => void
}) {
  const [target, setTarget] = useState('')
  const [linkKind, setLinkKind] = useState<LinkKind>('supports')
  const [reason, setReason] = useState('')
  const [failure, setFailure] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const base = `/portrait/${item.id}`
  const byId = new Map(items.map(row => [row.id, row]))
  const conflict = failure instanceof ApiError && failure.code === 'portrait_version_conflict'

  async function perform(action: () => Promise<void>) {
    setFailure(null)
    setBusy(true)
    try { await action() }
    catch (error) { setFailure(error) }
    finally { setBusy(false) }
  }

  function review(confirmation: Confirmation) {
    void perform(async () => {
      const saved = await api<Item>(`${base}/review`, { method: 'POST', body: { version: item.version, confirmation, reason } })
      onSave(saved, 'Решение по гипотезе сохранено.')
      setReason('')
    })
  }

  function addLink(event: FormEvent) {
    event.preventDefault()
    if (!target) return
    void perform(async () => {
      const saved = await api<Item>(`${base}/links`, { method: 'POST', body: { version: item.version, target_id: target, kind: linkKind } })
      onSave(saved, 'Связь сохранена.')
      setTarget('')
    })
  }

  function removeLink(id: string) {
    void perform(async () => {
      const saved = await api<Item>(`${base}/links/${id}?version=${item.version}`, { method: 'DELETE' })
      onSave(saved, 'Связь удалена.')
    })
  }

  function remove() {
    if (!window.confirm('Удалить элемент портрета, его историю, основания, которые использует только он, и связи? Ссылки на него в другой истории будут очищены.')) return
    void perform(async () => {
      await api<void>(`${base}?version=${item.version}`, { method: 'DELETE' })
      onDelete()
    })
  }

  return <section className="panel portrait-panel" aria-labelledby="portrait-detail-title">
    <div className="panel-heading">
      <h2 id="portrait-detail-title">Элемент портрета</h2>
      <div className="interest-actions">
        <button type="button" className="button compact" disabled={busy || conflict} onClick={onEdit}>Редактировать</button>
        <button type="button" className="button compact danger" disabled={busy || conflict} onClick={remove}>Удалить элемент</button>
      </div>
    </div>
    <PortraitValues value={item} topics={topics} />
    <p className="help">Версия {item.version} · запись <time dateTime={item.created_at}>{dateTime.format(new Date(item.created_at))}</time> · обновление <time dateTime={item.updated_at}>{dateTime.format(new Date(item.updated_at))}</time></p>
    {!item.active && <p className="help">Запись вне актуального портрета.</p>}
    <section className="portrait-section" aria-labelledby="portrait-bases-title">
      <h3 id="portrait-bases-title">Основания</h3>
      {item.sources.length ? item.sources.map(source => <details className="portrait-source" key={source.id}>
        <summary>{source.kind === 'manual' ? 'Открыть ручную заметку' : 'Открыть выбранную реплику'} · {source.occurred_on}</summary>
        <SourceValue source={source} />
      </details>) : <p className="help">Самоописание, введённое вручную.</p>}
    </section>
    {item.origin === 'hypothesis' && <section className="portrait-section" aria-labelledby="portrait-review-title">
      <h3 id="portrait-review-title">Решение по гипотезе</h3>
      <fieldset className="composer portrait-fields" disabled={busy || conflict}>
        <label htmlFor="portrait-review-reason">Причина решения</label>
        <input id="portrait-review-reason" value={reason} maxLength={240} onChange={event => setReason(event.target.value)} />
        <div className="interest-actions">
          <button type="button" className="button compact" disabled={item.confirmation === 'confirmed'} onClick={() => review('confirmed')}>Подтвердить гипотезу</button>
          <button type="button" className="button compact" disabled={item.confirmation === 'rejected'} onClick={() => review('rejected')}>Отклонить гипотезу</button>
          {item.confirmation !== 'unconfirmed' && <button type="button" className="button compact" onClick={() => review('unconfirmed')}>Снять подтверждение или отклонение</button>}
        </div>
      </fieldset>
    </section>}
    <section className="portrait-section" aria-labelledby="portrait-links-title">
      <h3 id="portrait-links-title">Связи</h3>
      {item.links.length > 0 && <ul className="portrait-links">
        {item.links.map(link => {
          const other = link.from_id === item.id ? link.to_id : link.from_id
          const label = byId.get(other)?.content
          return <li key={link.id}>
            <button type="button" className="dialog-link" onClick={() => onOpen(other)}>
              <span>{label ? shortText(label) : 'Открыть связанный элемент'}</span>
              <small>{linkLabels[link.kind]}{link.kind === 'clarifies' ? (link.from_id === item.id ? ' · уточняет' : ' · уточнено элементом') : ''}</small>
            </button>
            <button type="button" className="button compact" disabled={busy || conflict} onClick={() => removeLink(link.id)}>Убрать связь</button>
          </li>
        })}
      </ul>}
      {items.some(row => row.id !== item.id) ? <form onSubmit={addLink}>
        <fieldset className="composer portrait-fields" disabled={busy || conflict}>
          <div className="portrait-form-grid">
            <label>Связанный элемент<select aria-label="Связанный элемент" value={target} onChange={event => setTarget(event.target.value)} required>
              <option value="">Выберите элемент</option>
              {items.filter(row => row.id !== item.id).map(row => <option value={row.id} key={row.id}>{shortText(row.content)}</option>)}
            </select></label>
            <label>Тип связи<select aria-label="Тип связи" value={linkKind} onChange={event => setLinkKind(event.target.value as LinkKind)}>
              {Object.entries(linkLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select></label>
          </div>
          <button type="submit" className="button compact" disabled={!target}>Добавить связь</button>
        </fieldset>
      </form> : <p className="help">Связь можно добавить, когда в портрете есть ещё один элемент.</p>}
    </section>
    {busy && <p className="muted" role="status">Сохраняем изменения…</p>}
    {failure !== null && <p className="notice error" role="alert">{errorText(failure)} {conflict &&
      <button className="text-button" type="button" onClick={() => { setFailure(null); reload() }}>Загрузить актуальную версию</button>}</p>}
    <PortraitHistory itemId={item.id} version={item.version} topics={topics} />
  </section>
}
