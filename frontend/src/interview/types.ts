import type { ChatMessage, Operation } from '../api'
import type { Kind, Origin } from '../portrait/types'

export const modeLabels = {
  interview: 'Интервью',
  free: 'Свободная беседа',
  private: 'Приватная беседа',
}
export type Mode = keyof typeof modeLabels
export const scenarioLabels = {
  general: 'Обычная беседа',
  inquiry: 'Исследование вопроса',
  argument: 'Разбор аргумента',
  debate: 'Подготовка к дискуссии',
}
export type Scenario = keyof typeof scenarioLabels

interface Topic { label: string; sensitive: boolean }

export interface Session {
  id: string
  mode: Mode
  scenario?: Scenario
  goal: string | null
  opening: string
  use_portrait: boolean
  status: 'active' | 'paused' | 'completed'
  is_discussion?: boolean
  version: number
  updated_at: string
  pending_permission: Topic | null
  current_topic: Topic | null
}

export interface ConversationView {
  session: Session
  messages: ChatMessage[]
  operations: (Operation & { request_key: string })[]
  scenario_events?: { id: string; scenario: Scenario; goal: string | null; created_at: string }[]
  reflections?: { id: string; kind: 'question' | 'reflection'; content: string; created_at: string }[]
}

export interface InterviewSettings {
  provider: 'fixture' | 'openai'
  max_chars: number
  max_attempts: number
}

export interface Proposal {
  content: string
  kind: Kind
  origin: Origin
  conditions: string | null
  valid_from: string | null
  valid_until: string | null
  clarification: string | null
  target_id: string | null
  target_version: number | null
}

export interface Candidate {
  id: string
  version: number
  status: 'pending' | 'accepted' | 'rejected'
  proposal: Proposal
  evidence: Array<{ id: string; content: string }>
}

export function sessionPath(session: Session, suffix = '') {
  return `/interviews/${session.id}${suffix}${session.mode === 'private' ? '?private_session=true' : ''}`
}
