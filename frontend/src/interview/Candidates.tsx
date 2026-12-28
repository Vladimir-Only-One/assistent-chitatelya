import { useEffect, useState } from 'react'
import { DateField } from '../components/DateField'
import { api, errorText } from '../api'
import { kindLabels, originLabels, type Item } from '../portrait/types'
import type { Candidate, Proposal } from './types'

type Fields = Pick<Proposal, 'content' | 'kind' | 'origin' | 'conditions' | 'valid_from' | 'valid_until'>

export function Candidates({ sessionId, revision }: { sessionId: string; revision: number }) {
  const [rows, setRows] = useState<Candidate[]>([])
  const [error, setError] = useState('')
  const path = `/interviews/${sessionId}/candidates`
  useEffect(() => {
    let active = true
    api<Candidate[]>(path).then(value => {
      if (active) { setRows(value); setError('') }
    }).catch(error => { if (active) setError(errorText(error)) })
    return () => { active = false }
  }, [path, revision])

  return <section className="interview-candidates">
    <h3>Кандидаты в портрет</h3>
    {error && <p role="alert">{error}</p>}
    {!rows.length && !error && <p>Пока нет предложений.</p>}
    {rows.map(row => <CandidateCard key={row.id} row={row} path={path}
      onReview={updated => setRows(current => current.map(value => value.id === updated.id ? updated : value))} />)}
  </section>
}

function CandidateCard({ row, path, onReview }: { row: Candidate; path: string; onReview: (value: Candidate) => void }) {
  const proposal = row.proposal
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [current, setCurrent] = useState<Item>()
  const [comparisonError, setComparisonError] = useState('')
  const [asNew, setAsNew] = useState(false)
  const [targetVersion, setTargetVersion] = useState<number>()
  const [fields, setFields] = useState<Fields>({
    content: proposal.content, kind: proposal.kind, origin: proposal.origin, conditions: proposal.conditions,
    valid_from: proposal.valid_from, valid_until: proposal.valid_until,
  })

  async function loadTarget() {
    try {
      setCurrent(await api<Item>(`/portrait/${proposal.target_id}`))
      setTargetVersion(undefined)
      setComparisonError('')
    } catch (problem) { setComparisonError(errorText(problem)) }
  }

  async function review(decision: 'accept' | 'reject') {
    setBusy(true)
    setError('')
    try {
      onReview(await api<Candidate>(`${path}/${row.id}/review`, {
        method: 'POST',
        body: { version: row.version, decision, ...(decision === 'accept' ? {
          ...(editing ? fields : {}), as_new: asNew, ...(targetVersion ? { target_version: targetVersion } : {}),
        } : {}) },
      }))
    } catch (problem) { setError(errorText(problem)) }
    finally { setBusy(false) }
  }

  const canAccept = !proposal.target_id || asNew || (!!current && current.version === (targetVersion ?? proposal.target_version))
  return <article className="interview-candidate">
    <p><strong>{kindLabels[proposal.kind]}</strong> · {originLabels[proposal.origin]}</p>
    <p>{proposal.content}</p>
    {proposal.conditions && <p>Условия · {proposal.conditions}</p>}
    {(proposal.valid_from || proposal.valid_until) && <p>Период · {proposal.valid_from ?? '…'} — {proposal.valid_until ?? '…'}</p>}
    {proposal.clarification && <p>Что уточнить · {proposal.clarification}</p>}
    <details open={row.status === 'pending'}>
      <summary>Исходные реплики</summary>
      {row.evidence.map(evidence => <blockquote key={evidence.id}>{evidence.content}</blockquote>)}
    </details>
    {row.status !== 'pending' ? <p>{row.status === 'accepted' ? 'Принято в портрет' : 'Отклонено'}</p> :
      <form className="interview-form" onSubmit={event => { event.preventDefault(); void review('accept') }}>
        {proposal.target_id && <>
          <button type="button" onClick={loadTarget}>Показать текущий элемент для сравнения</button>
          {comparisonError && <p role="alert">{comparisonError}</p>}
          {current && <div>
            <p><strong>Текущая версия {current.version}</strong> · {kindLabels[current.kind]} · {originLabels[current.origin]}</p>
            <p>{current.content}</p>
            {current.conditions && <p>Условия · {current.conditions}</p>}
            {(current.valid_from || current.valid_until) && <p>Период · {current.valid_from ?? '…'} — {current.valid_until ?? '…'}</p>}
            {current.version !== proposal.target_version &&
              <button type="button" disabled={targetVersion === current.version} onClick={() => setTargetVersion(current.version)}>Уточнить эту версию</button>}
          </div>}
          <label><input type="checkbox" checked={asNew} onChange={event => setAsNew(event.target.checked)} /> Добавить как новый элемент</label>
        </>}
        {editing && <>
          <label>Формулировка<textarea required maxLength={1200} value={fields.content} onChange={event => setFields({ ...fields, content: event.target.value })} /></label>
          <label>Тип элемента<select value={fields.kind} onChange={event => setFields({ ...fields, kind: event.target.value as Fields['kind'] })}>
            {Object.entries(kindLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Происхождение<select value={fields.origin} onChange={event => setFields({ ...fields, origin: event.target.value as Fields['origin'] })}>
            {Object.entries(originLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label>Условия<textarea maxLength={500} value={fields.conditions ?? ''} onChange={event => setFields({ ...fields, conditions: event.target.value || null })} /></label>
          <div className="interview-actions">
            <DateField label="Начало периода" value={fields.valid_from ?? ''} onChange={value => setFields({ ...fields, valid_from: value || null })} />
            <DateField label="Конец периода" value={fields.valid_until ?? ''} min={fields.valid_from ?? undefined} onChange={value => setFields({ ...fields, valid_until: value || null })} />
          </div>
        </>}
        <div className="interview-actions">
          <button type="submit" disabled={busy || !canAccept}>{editing ? 'Принять с правками' : 'Принять'}</button>
          <button type="button" disabled={busy} onClick={() => setEditing(!editing)}>{editing ? 'Вернуться к предложению' : 'Изменить'}</button>
          <button type="button" disabled={busy} onClick={() => void review('reject')}>Отклонить</button>
        </div>
        {error && <p role="alert">{error}</p>}
      </form>}
  </article>
}
