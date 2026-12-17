/** Hide presentation-only fields without mutating parsed/raw source objects. */
export function syslogVisibleDetails(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(syslogVisibleDetails)
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).filter(([key]) =>
      !key.toLowerCase().includes('peer_mac') && !['mr_role', 'endpoint'].includes(key.toLowerCase()),
    ).map(([key, item]) => [key, syslogVisibleDetails(item)]))
  }
  return value
}

export type GroundSyslogTableKey = 'active-link-switch' | 'link-down' | 'link-up' | 'other'

export function classifyGroundSyslogRecord(value: { event_type?: unknown }): GroundSyslogTableKey {
  switch (String(value.event_type || '').trim().toUpperCase()) {
    case 'MESH_ACTIVELINK_SWITCH': return 'active-link-switch'
    case 'MESH_LINKDOWN': return 'link-down'
    case 'MESH_LINKUP': return 'link-up'
    default: return 'other'
  }
}
