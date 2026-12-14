import { apiRequest } from './client'

export interface LegacyMeshV1Source {
  source_id: string
  display_name: string
  schema_version: string
  session_count: number
  link_count: number
  event_count: number
  read_only: boolean
}

export interface LegacyMeshV1Summary {
  site_id: string
  available: boolean
  database_count: number
  readable_database_count: number
  unsupported_database_count: number
  session_count: number
  link_count: number
  event_count: number
  schema_versions: string[]
  sources: LegacyMeshV1Source[]
  read_only: boolean
  message: string
}

export interface LegacyMeshV1Session {
  session_ref: string
  source_id: string
  source_name: string
  raw_session_id: string
  radio: number | null
  peer_mac: string
  first_sample_time: string
  last_sample_time: string
  sample_count: number
  active_sample_count: number
  standby_sample_count: number
  schema_version: string
  capabilities: string[]
  read_only: boolean
}

export interface LegacyMeshV1SessionPage {
  items: LegacyMeshV1Session[]
  total: number
  page: number
  page_size: number
  read_only: boolean
}

export type LegacyMeshV1Record = Record<string, unknown>

export interface LegacyMeshV1ReplayPage {
  session_ref: string
  source_id: string
  raw_session_id: string
  page: number
  page_size: number
  link_total: number
  event_total: number
  links: LegacyMeshV1Record[]
  events: LegacyMeshV1Record[]
  has_more_links: boolean
  read_only: boolean
}

const root = '/api/rail-transit/mesh-analysis/legacy-v1'

function query(values: Record<string, string | number | undefined>): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  const text = params.toString()
  return text ? `?${text}` : ''
}

export const getLegacyMeshV1Summary = (signal?: AbortSignal): Promise<LegacyMeshV1Summary> => apiRequest(
  `${root}/summary`,
  signal ? { signal } : undefined,
)

export const listLegacyMeshV1Sessions = (
  values: { page?: number; page_size?: number; start_time?: string; end_time?: string; query?: string },
  signal?: AbortSignal,
): Promise<LegacyMeshV1SessionPage> => apiRequest(
  `${root}/sessions${query(values)}`,
  signal ? { signal } : undefined,
)

export const getLegacyMeshV1Replay = (
  sessionRef: string,
  values: { page?: number; page_size?: number; start_time?: string; end_time?: string },
  signal?: AbortSignal,
): Promise<LegacyMeshV1ReplayPage> => apiRequest(
  `${root}/sessions/${encodeURIComponent(sessionRef)}/replay${query(values)}`,
  signal ? { signal } : undefined,
)
