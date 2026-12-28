const labels: Record<string, string> = {
  title: 'Название', creator: 'Автор', date: 'Дата', language: 'Язык',
  publisher: 'Издательство', description: 'Описание', identifier: 'Идентификатор',
  subject: 'Тематика', rights: 'Права', contributor: 'Участник', format: 'Формат',
}

const languages = new Intl.DisplayNames('ru', { type: 'language', fallback: 'none' })

export function metadataLabel(key: string) {
  return Object.hasOwn(labels, key) ? labels[key] : key
}

export function metadataValue(key: string, value: string) {
  if (key === 'language') {
    const code = value.trim().replace(/_/g, '-')
    if (!/^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$/i.test(code)) return value
    try {
      const canonical = Intl.getCanonicalLocales(code)[0]
      const name = languages.of(canonical)
      return name ? name[0].toLocaleUpperCase('ru') + name.slice(1) : value
    } catch {
      return value
    }
  }
  if (key === 'date') {
    // Keep a year as a year and preserve dates in unrecognized formats verbatim.
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
    if (match) {
      const date = new Date(`${value}T00:00:00Z`)
      if (!Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value) {
        return `${match[3]}.${match[2]}.${match[1]}`
      }
    }
  }
  return value
}
