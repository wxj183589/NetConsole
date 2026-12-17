import { describe, expect, it } from 'vitest'
import { classifyGroundSyslogRecord, syslogVisibleDetails } from './groundSyslogPresentation'

describe('Syslog visible parsed details', () => {
  it('hides endpoint and Peer MAC fields recursively while preserving source and raw text', () => {
    const source = { mr_role: 'CT', peer_mac: 'abcd', details: [{ previous_peer_mac: 'ef01', endpoint: 'CW', peer_name: 'AP-1' }], raw_text: 'peer_mac abcd CT' }
    const before = JSON.stringify(source)
    expect(syslogVisibleDetails(source)).toEqual({ details: [{ peer_name: 'AP-1' }], raw_text: 'peer_mac abcd CT' })
    expect(JSON.stringify(source)).toBe(before)
  })
})

describe('Syslog table classification', () => {
  it('keeps the four WMESH categories independent and routes unknown records to other', () => {
    expect(['MESH_ACTIVELINK_SWITCH', 'MESH_LINKDOWN', 'MESH_LINKUP', 'CFGMAN_CFGCHANGED'].map((event_type) => classifyGroundSyslogRecord({ event_type }))).toEqual([
      'active-link-switch', 'link-down', 'link-up', 'other',
    ])
  })
})
