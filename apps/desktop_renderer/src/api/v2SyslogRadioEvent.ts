/** Read-time typed radio evidence from one verified native Syslog History segment. */
export interface IntegerSyslogRadioEvent {
  state: 'PARSED' | 'PARTIAL' | 'MALFORMED' | 'UNSUPPORTED' | 'RAW_ONLY'
  family: 'WMESH' | 'IFNET' | 'CFGMAN' | null
  event_type: string | null
  peer_mac: string | null
  previous_peer_mac: string | null
  reported_rssi: number | null
  previous_reported_rssi: number | null
  interface_name: string | null
  physical_state: string | null
  reason_code: string | null
  switch_reason_code: number | null
  old_active_link_missing: boolean | null
  peer_radio_mac?: string | null
  previous_peer_radio_mac?: string | null
  reported_peer_quantity?: number | null
  reported_link_quantity?: number | null
  reported_peer_radio_mode?: number | null
  reason_raw?: string | null
  interface_type?: string | null
}
