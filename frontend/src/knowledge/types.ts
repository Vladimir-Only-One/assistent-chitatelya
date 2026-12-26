export type SourceType = 'book_fragment' | 'reading_reflection' | 'conversation_reflection'
export type Group = 'nodes' | 'edges'
export type NodeKind = 'concept' | 'question'
export type EdgeKind = 'relates' | 'supports' | 'contradicts' | 'clarifies' | 'asks'
export type Status = 'draft' | 'confirmed'

export const sourceLabels: Record<SourceType, string> = {
  book_fragment: 'Фрагмент книги', reading_reflection: 'Запись чтения', conversation_reflection: 'Запись беседы',
}
export const nodeLabels: Record<NodeKind, string> = { concept: 'Понятие', question: 'Вопрос' }
export const edgeLabels: Record<EdgeKind, string> = {
  relates: 'Связано с', supports: 'Поддерживает', contradicts: 'Противоречит', clarifies: 'Уточняет', asks: 'Ставит вопрос',
}
export const statusLabels: Record<Status, string> = { draft: 'Черновик', confirmed: 'Подтверждено' }

export interface KnowledgeSource {
  id?: string
  source_type: SourceType
  source_id: string
  title: string
  text: string
  book_id: string | null
  section_id: string | null
  offset_char: number | null
  essay_id: string | null
  session_id: string | null
  record_id: string | null
}
export interface EdgeSummary {
  id: string; from_id: string; to_id: string; from_name: string; to_name: string
  kind: EdgeKind; explanation: string; status: Status; version: number
}
export interface Node {
  id: string; kind: NodeKind; name: string; description: string; status: Status; version: number
  sources?: KnowledgeSource[]; edges?: EdgeSummary[]
}
export interface Edge extends EdgeSummary { sources?: KnowledgeSource[] }
export type Item = Node | Edge
export interface Impact { version: number; impact: string; edges: EdgeSummary[]; source_count: number }
