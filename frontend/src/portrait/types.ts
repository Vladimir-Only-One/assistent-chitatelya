export const kindLabels = {
  belief: 'Ценность или убеждение', reasoning: 'Особенность рассуждения',
  life_context: 'Жизненный контекст', open_question: 'Открытый вопрос',
} as const
export const originLabels = { direct_statement: 'Прямое высказывание', observation: 'Наблюдение', hypothesis: 'Гипотеза' } as const
export const actualityLabels = { current: 'Актуально', past: 'Прошлая позиция', uncertain: 'Актуальность неясна' } as const
export const confirmationLabels = { unconfirmed: 'Без подтверждения', confirmed: 'Подтверждена пользователем', rejected: 'Отклонена пользователем' } as const
export const linkLabels = { supports: 'Поддержка', tension: 'Напряжение', clarifies: 'Уточнение' } as const

export type Kind = keyof typeof kindLabels
export type Origin = keyof typeof originLabels
export type Actuality = keyof typeof actualityLabels
export type Confirmation = keyof typeof confirmationLabels
export type LinkKind = keyof typeof linkLabels

export interface Fields {
  kind: Kind
  content: string
  origin: Origin
  actuality: Actuality
  arguments: string | null
  conditions: string | null
  valid_from: string | null
  valid_until: string | null
  topic_id: string | null
}

export interface Source {
  id: string
  kind: 'manual' | 'message'
  text: string | null
  occurred_on: string
  message_id: string | null
  dialog_id: string | null
  excerpt: string | null
}

export interface Link {
  id: string
  from_id: string
  to_id: string
  kind: LinkKind
  created_at: string
}

export interface Summary extends Fields {
  id: string
  version: number
  confirmation: Confirmation
  reviewed_at: string | null
  created_at: string
  updated_at: string
  active: boolean
}

export interface Item extends Summary { sources: Source[]; links: Link[] }
export interface Snapshot extends Fields {
  confirmation: Confirmation
  reviewed_at: string | null
  sources: Source[]
  links: Link[]
  redacted_links: boolean
}

export interface Change {
  version: number
  actor_id: string
  action: 'created' | 'edited' | 'reviewed' | 'link_added' | 'link_removed' | 'related_deleted' | 'interview_source_removed'
  reason: string | null
  previous: Snapshot | null
  current: Snapshot
  changed_at: string
}

export function shortText(text: string) {
  return text.length > 110 ? `${text.slice(0, 110)}…` : text
}
