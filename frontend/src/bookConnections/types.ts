export interface Model {
  summary: string; themes: string[]; claims: { kind: string; text: string }[]
}
export interface BookChoice {
  id: string; title: string; author: string; model: Model | null
  knowledge: { name: string; kind: 'concept' | 'question'; description: string }[]
}
export interface FragmentKey { book_id: string; section_id: string; offset_char: number }
export interface Fragment extends FragmentKey {
  id: string; position_id: string; heading: string | null; page_number: number | null
  section_position: number; book_title: string; text: string | null; available: boolean
}
export interface FragmentOption {
  section_id: string; offset_char: number; heading: string | null; page_number: number | null
  section_position: number; text: string
}
export interface BookPosition { id: string; book_id: string | null; title: string | null; available: boolean }
export interface Connection {
  id: string; topic: string; similarities: string; differences: string; interpretation: string; limitations: string
  status: 'draft' | 'confirmed'; version: number; books: BookPosition[]; fragments: Fragment[]
  sources_changed: boolean
  available_source_books: number; missing_sources: string[]
}
export interface ConnectionList {
  id: string; topic: string; status: Connection['status']; version: number; book_titles: (string | null)[]
}
export interface Values {
  topic: string; similarities: string; differences: string; interpretation: string; limitations: string
  book_ids: string[]; fragments: FragmentKey[]
}
export const statusLabel = { draft: 'Черновик', confirmed: 'Подтверждено' }
export function fragmentKey(f: FragmentKey) { return `${f.book_id}:${f.section_id}:${f.offset_char}` }
export function locationLabel(f: Pick<FragmentOption, 'heading' | 'page_number' | 'section_position' | 'offset_char'>) {
  return `${f.page_number ? `Страница ${f.page_number}` : f.heading || `Раздел ${f.section_position + 1}`} · позиция ${f.offset_char}`
}
