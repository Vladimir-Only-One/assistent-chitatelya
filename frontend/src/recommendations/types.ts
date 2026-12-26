export type SourceKind = 'book' | 'knowledge' | 'interest' | 'portrait' | 'edge' | 'connection'
export interface Source { kind: SourceKind; id: string; label: string }
export interface Reason extends Source { basis: 'goal' | 'selected' | 'interest' | 'portrait'; context: Source | null; excerpt?: string }
export interface Settings { use_interests: boolean; use_portrait: boolean; interest_ids: string[]; version: number }
export interface Entry {
  id: string; target_kind: 'book' | 'knowledge' | 'interest'; target_id: string; title: string | null
  available: boolean; insufficient: boolean; reasons: Reason[]; state: 'none' | 'saved' | 'rejected'
  decision_version: number; decision_reason: string; run_id?: string
}
export interface Run { id: string; goal: string; settings: Settings; created_at: string; items: Entry[] }
