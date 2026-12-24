export const statusLabels = {
  unexplored: 'Не исследовано',
  sustained: 'Устойчивый интерес',
  situational: 'Ситуативный интерес',
  potential: 'Потенциальный интерес',
  not_interested: 'Пока неинтересно',
  do_not_discuss: 'Не обсуждать',
} as const

export type InterestStatus = keyof typeof statusLabels

export interface InterestValues {
  status: InterestStatus
  motives: string[]
  note: string | null
}

export interface Topic {
  id: string
  name: string
  parent_id: string | null
  source: 'catalog' | 'personal'
  version: number
  preference: (InterestValues & { created_at: string; updated_at: string }) | null
  created_at: string
  updated_at: string
}

export interface TopicSnapshot {
  name: string
  parent_name: string | null
  parent_removed: boolean
}

export interface InterestChange {
  version: number
  kind: 'topic_created' | 'topic_updated' | 'preference_saved' | 'preference_reset'
  changed_at: string
  previous: TopicSnapshot | InterestValues | null
  current: TopicSnapshot | InterestValues | null
}

export interface TopicRow {
  topic: Topic
  depth: number
}

const topicCollator = new Intl.Collator('ru')

export function orderTopics(topics: Topic[]): TopicRow[] {
  const children = new Map<string | null, Topic[]>()
  for (const topic of topics) {
    const siblings = children.get(topic.parent_id) ?? []
    siblings.push(topic)
    children.set(topic.parent_id, siblings)
  }
  for (const siblings of children.values()) siblings.sort((first, second) => topicCollator.compare(first.name, second.name))
  const pending = (children.get(null) ?? []).map(topic => ({ topic, depth: 0 })).reverse()
  const result: TopicRow[] = []
  while (pending.length) {
    const row = pending.pop()!
    result.push(row)
    const descendants = children.get(row.topic.id) ?? []
    for (let index = descendants.length - 1; index >= 0; index--) {
      pending.push({ topic: descendants[index], depth: row.depth + 1 })
    }
  }
  return result
}

export function allowedParents(rows: TopicRow[], current: string): TopicRow[] {
  const blocked = new Set([current])
  return rows.filter(({ topic }) => {
    if (topic.parent_id && blocked.has(topic.parent_id)) blocked.add(topic.id)
    return !blocked.has(topic.id)
  })
}
