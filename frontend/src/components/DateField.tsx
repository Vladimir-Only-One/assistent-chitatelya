import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ClipboardEvent } from 'react'
import { createPortal } from 'react-dom'

type Props = {
  label: string
  value: string
  onChange: (value: string) => void
  type?: 'date' | 'datetime-local'
  min?: string
  max?: string
  required?: boolean
  disabled?: boolean
}

const pad = (n: number) => String(n).padStart(2, '0')
const dayKey = (d: Date) => `${String(d.getFullYear()).padStart(4, '0')}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
const parseDay = (s: string) => {
  const [y, m, d] = s.slice(0, 10).split('-').map(Number)
  const date = new Date(2000, 0, 1, 12)
  date.setFullYear(y, m - 1, d)
  return date
}
const shiftDay = (d: Date, amount: number) => {
  const next = new Date(d)
  next.setDate(next.getDate() + amount)
  return next
}
const shiftMonth = (d: Date, amount: number) => {
  const next = new Date(d)
  const day = next.getDate()
  next.setDate(1)
  next.setMonth(next.getMonth() + amount)
  const last = new Date(next.getFullYear(), next.getMonth() + 1, 0).getDate()
  next.setDate(Math.min(day, last))
  return next
}
const monthFormat = new Intl.DateTimeFormat('ru-RU', { month: 'long', year: 'numeric' })
const fullFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'full' })
const weekdays = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']

type Segment = 'day' | 'month' | 'year' | 'hour' | 'minute' | 'second'
type Parts = Record<Segment, string>
const segments: Segment[] = ['day', 'month', 'year', 'hour', 'minute', 'second']
const segmentLabels: Record<Segment, string> = {
  day: 'день', month: 'месяц', year: 'год', hour: 'час', minute: 'минута', second: 'секунда',
}
const segmentHints: Record<Segment, string> = {
  day: 'дд', month: 'мм', year: 'гггг', hour: 'чч', minute: 'мм', second: 'сс',
}
const emptyParts = (): Parts => ({ day: '', month: '', year: '', hour: '', minute: '', second: '' })
function partsFromValue(value: string, type: Props['type']): Parts {
  if (!value) return emptyParts()
  const [date, time = '00:00:00'] = value.split('T')
  const [year, month, day] = date.split('-')
  const [hour, minute, second = '00'] = time.split(':')
  return { year: year || '', month: month || '', day: day || '',
    hour: type === 'datetime-local' ? hour : '', minute: type === 'datetime-local' ? minute : '',
    second: type === 'datetime-local' ? second : '' }
}

function parseValue(text: string, type: Props['type']): string | null {
  const trimmed = text.trim()
  if (!trimmed) return ''
  const local = /^(\d{2})\.(\d{2})\.(\d{4})(?:\s+(\d{2}):(\d{2})(?::(\d{2}))?)?$/.exec(trimmed)
  const iso = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2}))?)?$/.exec(trimmed)
  if (!local && !iso) return null
  const year = local ? local[3] : iso![1]
  const month = local ? local[2] : iso![2]
  const day = local ? local[1] : iso![3]
  const hour = (local || iso)![4] ?? '00'
  const minute = (local || iso)![5] ?? '00'
  const second = (local || iso)![6] ?? '00'
  const key = `${year}-${month}-${day}`
  if (Number(year) < 1 || dayKey(parseDay(key)) !== key || +hour > 23 || +minute > 59 || +second > 59) return null
  if (type !== 'datetime-local' && (local || iso)![4]) return null
  return type === 'datetime-local' ? `${key}T${hour}:${minute}:${second}` : key
}

export function DateField({ label, value, onChange, type = 'date', min, max, required, disabled }: Props) {
  const id = useId()
  const trigger = useRef<HTMLButtonElement>(null)
  const inputs = useRef<Partial<Record<Segment, HTMLInputElement | null>>>({})
  const advancing = useRef(false)
  const lastValue = useRef(value)
  const [parts, setParts] = useState<Parts>(() => partsFromValue(value, type))
  const [touched, setTouched] = useState(false)
  const popup = useRef<HTMLDivElement>(null)
  const focusDay = useRef(false)
  const [open, setOpen] = useState(false)
  const [day, setDay] = useState(() => new Date())
  const [position, setPosition] = useState({ top: 0, left: 0 })
  const selected = value.slice(0, 10)
  const today = dayKey(new Date())
  const allowed = (key: string) => (!min || key >= min.slice(0, 10)) && (!max || key <= max.slice(0, 10))
  const visibleSegments = type === 'datetime-local' ? segments : segments.slice(0, 3)
  const anyPart = visibleSegments.some(part => parts[part] !== '')
  const complete = visibleSegments.every(part => parts[part].length === (part === 'year' ? 4 : 2))
  const draft = complete
    ? `${parts.day}.${parts.month}.${parts.year}${type === 'datetime-local' ? ` ${parts.hour}:${parts.minute}:${parts.second}` : ''}` : ''
  const parsed = complete ? parseValue(draft, type) : anyPart ? null : ''
  const valid = parsed !== null && (!parsed || allowed(parsed.slice(0, 10)))
  const validation = valid ? '' : parsed === null ? 'Укажите дату в указанном формате.' : 'Дата вне допустимого периода.'

  useLayoutEffect(() => {
    if (value !== lastValue.current) {
      lastValue.current = value
      setParts(partsFromValue(value, type))
      setTouched(false)
    }
  }, [value, type])
  useLayoutEffect(() => { inputs.current.day?.setCustomValidity(validation) }, [validation])

  function commit(next: string, force = false) {
    lastValue.current = next
    if (force || next !== value) onChange(next)
  }
  function updateParts(next: Parts) {
    setParts(next)
    const ready = visibleSegments.every(part => next[part].length === (part === 'year' ? 4 : 2))
    const text = `${next.day}.${next.month}.${next.year}${type === 'datetime-local' ? ` ${next.hour}:${next.minute}:${next.second}` : ''}`
    const result = ready ? parseValue(text, type) : null
    commit(result !== null && (!result || allowed(result.slice(0, 10))) ? result : '')
  }
  function focusSegment(index: number) {
    const target = inputs.current[visibleSegments[index]]
    target?.focus()
    target?.select()
  }
  function changePart(part: Segment, text: string) {
    const digits = text.replace(/\D/g, '').slice(0, part === 'year' ? 4 : 2)
    const limit = part === 'day' ? 31 : part === 'month' ? 12 : part === 'hour' ? 23 : 59
    let entry = digits
    if (part !== 'year' && digits.length === 1 && +digits > Math.floor(limit / 10)) entry = '0' + digits
    updateParts({ ...parts, [part]: entry })
    if (entry.length === (part === 'year' ? 4 : 2)) {
      const index = visibleSegments.indexOf(part)
      if (index < visibleSegments.length - 1) {
        advancing.current = true
        focusSegment(index + 1)
        advancing.current = false
      }
    }
  }
  function finishPart(part: Segment) {
    const text = parts[part]
    if (!advancing.current && part !== 'year' && text.length === 1) {
      updateParts({ ...parts, [part]: text.padStart(2, '0') })
    }
  }
  function pasteDate(e: ClipboardEvent<HTMLInputElement>) {
    const result = parseValue(e.clipboardData.getData('text'), type)
    if (result === null || !result || !allowed(result.slice(0, 10))) return
    e.preventDefault()
    setParts(partsFromValue(result, type)); setTouched(false); commit(result, true)
  }
  function segmentKey(e: KeyboardEvent<HTMLInputElement>, part: Segment, index: number) {
    if (e.altKey && e.key === 'ArrowDown') { e.preventDefault(); show(); return }
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      const next = index + (e.key === 'ArrowLeft' ? -1 : 1)
      if (next >= 0 && next < visibleSegments.length) { e.preventDefault(); focusSegment(next) }
    }
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault()
      const ranges: Record<Segment, [number, number]> = {
        day: [1, 31], month: [1, 12], year: [1, 9999], hour: [0, 23], minute: [0, 59], second: [0, 59],
      }
      const [minPart, maxPart] = ranges[part]
      const current = parts[part] ? Number(parts[part]) : minPart
      const next = Math.max(minPart, Math.min(maxPart, current + (e.key === 'ArrowUp' ? 1 : -1)))
      updateParts({ ...parts, [part]: String(next).padStart(part === 'year' ? 4 : 2, '0') })
      requestAnimationFrame(() => inputs.current[part]?.select())
    }
    if (e.key === 'Backspace' && !parts[part] && index > 0) { e.preventDefault(); focusSegment(index - 1) }
    if (e.key === '.' || e.key === ':' || e.key === '/' || e.key === ' ') {
      e.preventDefault()
      if (index < visibleSegments.length - 1) focusSegment(index + 1)
    }
  }

  function close(restore = false) {
    setOpen(false)
    if (restore) trigger.current?.focus()
  }
  function show() {
    if (open) { close(); return }
    let initial = selected ? parseDay(selected) : new Date()
    if (Number.isNaN(initial.getTime())) initial = new Date()
    if (min && dayKey(initial) < min.slice(0, 10)) initial = parseDay(min)
    if (max && dayKey(initial) > max.slice(0, 10)) initial = parseDay(max)
    focusDay.current = true
    setDay(initial)
    setOpen(true)
  }
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const rect = trigger.current?.getBoundingClientRect()
      if (!rect) return
      const width = popup.current?.offsetWidth || 300
      const height = popup.current?.offsetHeight || 330
      const left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))
      const top = rect.bottom + height + 8 <= window.innerHeight ? rect.bottom + 5 : Math.max(8, rect.top - height - 5)
      setPosition({ left, top })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true) }
  }, [open])
  useLayoutEffect(() => {
    if (open && focusDay.current) {
      popup.current?.querySelector<HTMLButtonElement>('[data-current-day="true"]')?.focus()
      focusDay.current = false
    }
  }, [open, day])
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => {
      if (!popup.current?.contains(e.target as Node) && !trigger.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  function choose(key: string) {
    if (!allowed(key)) return
    const time = value.includes('T') ? value.slice(11) : '00:00:00'
    const next = type === 'date' ? key : `${key}T${time}`
    setParts(partsFromValue(next, type)); setTouched(false); commit(next, true)
    close(true)
  }
  function onDayKey(e: KeyboardEvent<HTMLButtonElement>, current: Date) {
    let next: Date | undefined
    if (e.key === 'ArrowLeft') next = shiftDay(current, -1)
    if (e.key === 'ArrowRight') next = shiftDay(current, 1)
    if (e.key === 'ArrowUp') next = shiftDay(current, -7)
    if (e.key === 'ArrowDown') next = shiftDay(current, 7)
    if (e.key === 'Home') next = shiftDay(current, -((current.getDay() + 6) % 7))
    if (e.key === 'End') next = shiftDay(current, 6 - ((current.getDay() + 6) % 7))
    if (e.key === 'PageUp') next = shiftMonth(current, e.shiftKey ? -12 : -1)
    if (e.key === 'PageDown') next = shiftMonth(current, e.shiftKey ? 12 : 1)
    if (next) {
      e.preventDefault()
      if (allowed(dayKey(next))) { focusDay.current = true; setDay(next) }
    }
  }
  const first = new Date(day)
  first.setDate(1)
  const gridStart = shiftDay(first, -((first.getDay() + 6) % 7))
  const days = Array.from({ length: 42 }, (_, i) => shiftDay(gridStart, i))
  const navigate = (amount: number) => {
    let next = shiftMonth(day, amount)
    if (min && dayKey(next) < min.slice(0, 10)) next = parseDay(min)
    if (max && dayKey(next) > max.slice(0, 10)) next = parseDay(max)
    setDay(next)
  }

  return <div className="date-field">
    <label id={id + '-label'} htmlFor={id + '-day'}>{label}</label>
    <div className="date-field-input">
      <div className="date-field-segments" role="group" aria-labelledby={id + '-label'}
        onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setTouched(true) }}>
        {visibleSegments.map((part, index) => <span className="date-field-segment" key={part}>
          {index > 0 && <span className="date-field-separator" aria-hidden="true">{index === 3 ? ' ' : index < 3 ? '.' : ':'}</span>}
          <input ref={element => { inputs.current[part] = element }} id={id + '-' + part} type="text"
            inputMode="numeric" autoComplete="off" spellCheck={false} value={parts[part]} placeholder={segmentHints[part]}
            maxLength={part === 'year' ? 4 : 2} data-segment={part} required={required} disabled={disabled}
            aria-label={`${label}: ${segmentLabels[part]}`} aria-invalid={touched && !valid || undefined}
            aria-describedby={touched && !valid ? id + '-error' : undefined}
            onFocus={e => e.currentTarget.select()} onBlur={() => finishPart(part)} onChange={e => changePart(part, e.target.value)}
            onPaste={pasteDate} onKeyDown={e => segmentKey(e, part, index)} />
        </span>)}
      </div>
      <button ref={trigger} type="button" className="date-field-trigger" disabled={disabled}
        aria-label={`Календарь: ${label}`} aria-haspopup="dialog" aria-expanded={open} onClick={show}>
        <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <rect x="3" y="5" width="18" height="16" rx="2" /><path d="M7 3v4m10-4v4M3 10h18" />
        </svg>
      </button>
    </div>
    {touched && !valid && <small id={id + '-error'} className="date-field-error">{validation}</small>}
    {open && createPortal(<div ref={popup} className="reader-calendar" role="dialog" aria-label={`Календарь: ${label}`}
      style={position} onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close(true) } }}>
      <div className="reader-calendar-heading">
        <button type="button" aria-label="Предыдущий месяц" onClick={() => navigate(-1)}>‹</button>
        <strong aria-live="polite">{monthFormat.format(day)}</strong>
        <button type="button" aria-label="Следующий месяц" onClick={() => navigate(1)}>›</button>
      </div>
      <div className="reader-calendar-grid">
        {weekdays.map(name => <span className="reader-calendar-weekday" key={name}>{name}</span>)}
        {days.map(date => {
          const key = dayKey(date)
          return <button type="button" key={key} disabled={!allowed(key)} aria-label={fullFormat.format(date)}
            aria-pressed={key === selected} data-current-day={key === dayKey(day)}
            data-outside={date.getMonth() !== day.getMonth()} data-today={key === today}
            tabIndex={key === dayKey(day) ? 0 : -1} onKeyDown={e => onDayKey(e, date)}
            onClick={() => choose(key)}>{date.getDate()}</button>
        })}
      </div>
      <div className="reader-calendar-footer">
        <button type="button" onClick={() => { setParts(emptyParts()); setTouched(false); commit(''); close(true) }}>Удалить</button>
        <button type="button" disabled={!allowed(today)} onClick={() => choose(today)}>Сегодня</button>
      </div>
    </div>, document.body)}
  </div>
}
