export interface Choice { id: string; title: string }
export interface Question { id: string; name: string }
export interface ExternalSettings {
  provider: string; enabled: boolean; request_limit: number; budget: number | string
  used_requests: number; used_cost: number | string
}
export interface Search {
  id: string; query: string; provider: string; status: string; created_at: string
  book_id?: string | null; question_id?: string | null; materials?: Material[]
}
export interface Preview extends Search {
  transmitted_fields: string[]; request_limit: number; budget: number | string; estimated_cost: number | string
  used_requests: number; used_cost: number | string
}
export interface Material {
  id: string; search_id: string; title: string; author: string | null; url: string; excerpt: string
  limitations: string; fixture: boolean; received_at: string; state: 'new' | 'saved' | 'rejected'
  verification: 'unverified' | 'user_reviewed'; note: string; book_id: string | null
  question_id: string | null; version: number
  query?: string; provider?: string
}
