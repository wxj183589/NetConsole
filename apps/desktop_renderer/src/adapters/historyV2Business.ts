import { getGroundQuickPing, getGroundQuickPingSamples, listGroundPingSamples, listGroundSyslogRecords } from '../api/groundUnattended'
import { getMeshAnalysisSession, listMeshLinks, listMeshSwitchEvents } from '../api/meshAnalysis'
import { formatMeshViewportTimestamp, meshTimestampMillis } from '../components/mesh-analysis/meshChartViewport'
import type { MeshLinkDetail } from '../types/meshAnalysis'
import type { HistoryV2Adapter, HistoryV2Domain, HistoryV2Event, HistoryV2Point, HistoryV2Query, HistoryV2Result } from '../types/historyV2'
import { parseUtcDateTime } from '../utils/dateTime'
import { getImportedQuickPingHistory } from '../api/v2ImportedQuickPingHistory'

function resultFor(domain: HistoryV2Domain, query: HistoryV2Query): HistoryV2Result {
  return {
    domain, query, points: [], events: [], full_start_time: query.start_time,
    full_end_time: query.end_time, next_cursor: null, truncated: false, cache: 'miss', source_mode: 'archive-read-only',
  }
}

function selectedSite(query: HistoryV2Query): string {
  if (!query.site_id) throw new Error('请选择要查询的局点')
  return query.site_id
}

function pageNumber(query: HistoryV2Query): number {
  const page = Number(query.cursor || '1')
  if (!Number.isSafeInteger(page) || page < 1) throw new Error('历史查询页码无效')
  return page
}

function point(timestamp: string, metric: string, value: number | null, unit: string, sourceId: string, rawRef?: string): HistoryV2Point {
  return { timestamp, metric, value, unit, source_id: sourceId, raw_ref: rawRef, aggregation_type: 'raw', data_quality: value === null ? 'gap' : 'raw' }
}

export const quickPingHistoryAdapter: HistoryV2Adapter = {
  domain: 'ground',
  async query(query, signal) {
    const site = selectedSite(query)
    const result = resultFor('ground', query)
    if (!query.session_id || !query.target_ip) return { ...result, source_status: '请选择 Quick Ping 任务和目标地址' }
    const run = await getGroundQuickPing(query.session_id, { signal }, site)
    signal?.throwIfAborted()
    if (run.site_id !== site) throw new Error('Quick Ping 任务不属于当前局点')
    const target = run.targets.find((entry) => entry.target_ip === query.target_ip)
    if (!target) throw new Error('地址不属于所选 Quick Ping 任务')
    const page = await getGroundQuickPingSamples(run.run_id, {
      expected_site_id: site, target_ip: target.target_ip, start_time: query.start_time, end_time: query.end_time,
      limit: Math.min(1_000, query.limit), cursor: query.cursor,
      include_total: !query.cursor,
    }, { signal })
    signal?.throwIfAborted()
    if (page.run_id !== run.run_id) throw new Error('Quick Ping 样本任务不匹配')
    const source = 'ground.quick_ping'
    const requested = new Set(query.metric)
    result.business_context = {
      site_id: site, session_id: run.run_id, train_id: target.train_id, train_no: target.train_no,
      device_id: target.mr_id, device_role: target.mr_role, mr_name: target.mr_name,
      station_name: target.station, device_name: target.current_ap_name, target_ip: target.target_ip,
      source_id: source, context_source: 'historical',
    }
    for (const row of page.items) {
      if (row.site_id !== site || row.target_ip !== target.target_ip || row.quick_ping_run_id !== run.run_id) {
        throw new Error('Quick Ping 样本归属不匹配')
      }
      const sample = row.sample as { ok?: boolean | null; rtt_ms?: number; seq?: number | null; error?: string } | undefined
      const timestamp = parseUtcDateTime(String(row.received_at || ''))?.toISOString()
      if (!timestamp) continue
      const ref = sample?.seq == null ? undefined : JSON.stringify([run.run_id, target.target_ip, timestamp, sample.seq])
      const rtt = sample?.ok === true && typeof sample.rtt_ms === 'number' && Number.isFinite(sample.rtt_ms) ? sample.rtt_ms : null
      const loss = typeof sample?.ok === 'boolean' ? (sample.ok ? 0 : 100) : null
      if (requested.has('quick_ping_rtt')) result.points.push(point(timestamp, 'quick_ping_rtt', rtt, 'ms', source, ref))
      if (requested.has('quick_ping_loss')) result.points.push(point(timestamp, 'quick_ping_loss', loss, '%', source, ref))
    }
    for (const event of run.loss_events || []) {
      const timestamp = parseUtcDateTime(String(event.started_at || ''))?.toISOString()
      if (!timestamp || timestamp < query.start_time || timestamp > query.end_time || event.target_ip !== target.target_ip) continue
      result.events.push({
        event_id: JSON.stringify([run.run_id, target.target_ip, event.event_key || event.id, timestamp]), timestamp,
        event_type: 'quick_ping_loss', label: 'Quick Ping 丢包事件', severity: 'warning', source_id: source,
        time_semantic: 'event_time', details: { target_ip: target.target_ip, device_id: target.mr_id, train_id: target.train_id },
      })
    }
    result.points.sort((left, right) => left.timestamp.localeCompare(right.timestamp))
    result.next_cursor = page.next_cursor && page.next_cursor !== query.cursor ? page.next_cursor : null
    result.truncated = page.has_more
    result.page_info = { count: page.items.length, total: page.total }
    result.source_status = page.scan_budget_exhausted ? '已达到 Raw 扫描预算，可继续读取' : run.error || run.state
    return result
  },
}

export const importedV1QuickPingHistoryAdapter: HistoryV2Adapter = {
  domain: 'ground',
  async query(query, signal) {
    const site = selectedSite(query)
    const result = resultFor('ground', query)
    const imported = await getImportedQuickPingHistory(site, query.start_time, query.end_time, signal)
    signal?.throwIfAborted()
    if (imported.origin !== 'IMPORTED_V1') throw new Error('导入历史来源标识无效')
    result.imported_quick_ping_facts = imported.facts
    result.imported_quick_ping_run_totals = imported.run_totals
    result.business_context = { site_id: site, source_id: 'ground.quick_ping.imported_v1', context_source: 'historical' }
    result.events = imported.events.map((event) => ({
      event_id: event.event_id, timestamp: event.occurred_at, event_type: event.event_type,
      label: 'V1 ' + event.event_type, severity: event.state === 'FAILED' ? 'warning' : 'info',
      source_id: 'ground.quick_ping.imported_v1', time_semantic: 'event_time',
      details: { source_run_id: event.source_run_id, state: event.state },
    }))
    const conflicts = imported.facts.filter((fact) => fact.mapping_status !== 'MATCH').length
    result.source_status = [
      'V1 导入聚合摘要，时间按来源记录原时区比较后展示为 ISO 时间；没有逐包样本，不绘制 native 三探针轨道。',
      conflicts ? conflicts + ' 条映射与当前 Static 地址快照冲突，已从可信结果中隔离。' : undefined,
      imported.complete ? undefined : '结果已截断，当前只显示部分记录。缩小时间范围后重新查询。',
    ].filter(Boolean).join(' ')
    result.page_info = { count: imported.facts.length, total: imported.complete ? imported.facts.length : null }
    return result
  },
}

export const fleetPingHistoryAdapter: HistoryV2Adapter = {
  domain: 'ground',
  async query(query, signal) {
    const site = selectedSite(query)
    const result = resultFor('ground', query)
    if (!query.session_id || !query.target_ip || !query.mr_id) return { ...result, source_status: '请选择 Heartbeat 采集批次和目标地址' }
    const page = pageNumber(query)
    const samples = await listGroundPingSamples({
      expected_site_id: site, run_id: query.session_id, mr_id: query.mr_id, target_ip: query.target_ip,
      query_identity: query.query_identity, start_time: query.start_time, end_time: query.end_time, page, page_size: 200,
    }, { signal })
    signal?.throwIfAborted()
    const source = 'ground.fleet_ping'
    const requested = new Set(query.metric)
    const first = samples.items[0]
    result.business_context = {
      site_id: site, session_id: query.session_id, device_id: query.mr_id, target_ip: query.target_ip,
      train_id: first?.train_id, train_no: first?.train_no, mr_name: first?.mr_name,
      device_role: first?.mr_position_code, station_name: first?.station, source_id: source, context_source: 'historical',
    }
    for (const row of samples.items) {
      if (row.mr_id !== query.mr_id || row.target_ip !== query.target_ip) throw new Error('Heartbeat 样本归属不匹配')
      const timestamp = parseUtcDateTime(row.ts)?.toISOString()
      if (!timestamp) continue
      if (requested.has('ping_rtt')) result.points.push(point(timestamp, 'ping_rtt', row.ok ? row.rtt_display_ms : null, 'ms', source, row.sample_id))
      if (requested.has('ping_loss')) result.points.push(point(timestamp, 'ping_loss', row.loss_percent, '%', source, row.sample_id))
      if (row.connection_state !== 'RECOVERED' && row.connection_state !== 'OFFLINE') continue
      const stateTime = parseUtcDateTime(row.state_effective_at || row.ts)?.toISOString()
      if (!stateTime || stateTime < query.start_time || stateTime > query.end_time) continue
      result.events.push({
        event_id: JSON.stringify([query.session_id, query.mr_id, query.target_ip, row.connection_state, stateTime]),
        timestamp: stateTime, event_type: row.connection_state, label: row.connection_state === 'RECOVERED' ? 'Heartbeat 探测恢复' : 'Heartbeat 探测不可达',
        source_id: source, severity: row.connection_state === 'RECOVERED' ? 'info' : 'warning', time_semantic: 'event_time',
        raw_ref: row.sample_id, details: { target_ip: row.target_ip, mr_id: row.mr_id, ap: row.current_ap_name, station: row.station, section: row.section },
      })
    }
    result.points.sort((left, right) => left.timestamp.localeCompare(right.timestamp))
    result.events = [...new Map(result.events.map((event) => [event.event_id, event])).values()]
    const more = samples.total_exact === false ? samples.items.length === samples.page_size : page * samples.page_size < samples.total
    result.truncated = more || Boolean(samples.diagnostics?.truncated)
    result.next_cursor = more && page < 200 ? String(page + 1) : null
    result.source_status = samples.diagnostics?.no_data_reason || (!samples.items.length ? '当前范围无 Heartbeat 探测样本' : undefined)
    return result
  },
}

const meshMetric: Record<string, [keyof MeshLinkDetail, string]> = {
  rssi: ['rssi', 'dBm'], cpu: ['local_cpu_percent', '%'], memory: ['local_mem_percent', '%'],
  tx_busy: ['local_tx_busy', '%'], rx_busy: ['local_rx_busy', '%'], noise: ['local_noise_dbm', 'dBm'],
  rate: ['local_rate_raw', 'Mbps'],
  tx_des_free_cnt: ['local_tx_des_free_cnt', 'count'],
}

function numericMetricValue(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value !== 'string' || !value.trim()) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : null
}

export const meshSessionHistoryAdapter: HistoryV2Adapter = {
  domain: 'mesh',
  async query(query, signal) {
    const site = selectedSite(query)
    const result = resultFor('mesh', query)
    if (!query.session_id || !query.peer_ap_mac) return { ...result, source_status: '请选择 MESH 会话并输入对端 AP MAC' }
    const detail = await getMeshAnalysisSession(query.session_id, signal, site)
    signal?.throwIfAborted()
    if (detail.session.site_id !== site || detail.session.session_id !== query.session_id) throw new Error('MESH 会话不属于当前局点')
    const page = pageNumber(query)
    const start = Date.parse(query.start_time)
    const end = Date.parse(query.end_time)
    if (!Number.isFinite(start) || !Number.isFinite(end) || start > end) throw new Error('MESH 时间范围无效')
    // Compact MESH stores local wall-clock timestamps; both business endpoints compare that format.
    const range = {
      site_id: site, time_from: formatMeshViewportTimestamp(start), time_to: formatMeshViewportTimestamp(end),
      page, page_size: 200, radio: query.radio,
    }
    const [links, events] = await Promise.all([
      listMeshLinks(query.session_id, { ...range, peer_ap_mac: query.peer_ap_mac, exact_ap: true }, signal),
      listMeshSwitchEvents(query.session_id, range, signal),
    ])
    signal?.throwIfAborted()
    const source = 'mesh.history'
    const engineering = detail.historical_engineering_context
    result.business_context = {
      site_id: site, session_id: query.session_id, train_no: detail.session.train_name,
      mr_name: detail.session.mr_name, device_role: detail.session.mr_role, device_id: engineering?.device_uuid,
      line_id: engineering?.line_id, line_name: engineering?.line_name, station_id: engineering?.station_id,
      station_name: engineering?.station_name, peer_ap_mac: query.peer_ap_mac,
      context_source: engineering?.available ? 'historical' : 'unavailable', source_id: source,
    }
    const peerMacs = new Set([query.peer_ap_mac, ...links.items.flatMap((row) => [row.peer_mac, row.peer_radio_mac])].filter(Boolean).map((mac) => String(mac).replace(/[^a-f0-9]/gi, '').toLowerCase()))
    let previousMillis: number | null = null
    for (const row of links.items) {
      const millis = meshTimestampMillis(row.timestamp)
      if (millis === null) continue
      const timestamp = new Date(millis).toISOString()
      const rawRef = JSON.stringify([query.session_id, row.source_file_id, row.record_id, row.source_line_number])
      for (const metric of query.metric || []) {
        const definition = meshMetric[metric]
        if (!definition) continue
        const value = row[definition[0]]
        if (row.monitor_gap_before && millis > Date.parse(query.start_time)) {
          const gap = previousMillis === null ? millis - 1 : Math.max(previousMillis, millis - 1)
          result.points.push(point(new Date(gap).toISOString(), metric, null, definition[1], source))
        }
        result.points.push(point(timestamp, metric, numericMetricValue(value), definition[1], source, rawRef))
      }
      previousMillis = millis
      if (row.event_type || row.monitor_gap_before) result.events.push({
        event_id: JSON.stringify([query.session_id, 'link', row.record_id]), timestamp, source_id: source, raw_ref: rawRef,
        event_type: row.event_type || 'monitor_gap', label: row.event_type || '采集间断',
        severity: row.warning || row.monitor_gap_before ? 'warning' : 'info', time_semantic: 'sample_time',
        details: { link_id: row.record_id, mr_name: row.mr_name, ap_name: row.peer_ap_name, peer_mac: row.peer_mac, station: row.station, link_status: row.link_status, link_role: row.link_role },
      })
    }
    for (const event of events.items) {
      const millis = meshTimestampMillis(event.timestamp)
      if (millis === null || ![event.from_peer_mac, event.to_peer_mac].some((mac) => mac && peerMacs.has(mac.replace(/[^a-f0-9]/gi, '').toLowerCase()))) continue
      result.events.push({
        event_id: JSON.stringify([query.session_id, 'switch', event.event_id]), timestamp: new Date(millis).toISOString(),
        source_id: source, event_type: event.event_type, label: event.event_type,
        severity: event.warning ? 'warning' : 'info', time_semantic: 'event_time',
        details: { from: event.from_peer_mac, to: event.to_peer_mac, station: event.station, mr_name: event.mr_name },
      })
    }
    result.truncated = page * range.page_size < Math.max(links.total, events.total)
    result.mesh_links = links.items.map((row) => {
      const timestamp = meshTimestampMillis(row.timestamp)
      return timestamp === null ? row : { ...row, timestamp: new Date(timestamp).toISOString() }
    })
    result.page_info = { count: links.items.length, total: links.total }
    result.next_cursor = result.truncated ? String(page + 1) : null
    result.source_status = detail.session.parsed_message || detail.session.parsed_status
    return result
  },
}

export const syslogHistoryAdapter: HistoryV2Adapter = {
  domain: 'syslog',
  async query(query, signal) {
    const site = selectedSite(query)
    const result = resultFor('syslog', query)
    const page = pageNumber(query)
    const logs = await listGroundSyslogRecords({
      expected_site_id: site, mr_id: query.mr_id, start_time: query.start_time, end_time: query.end_time,
      page, page_size: 200, sort_order: 'asc',
    }, { signal })
    signal?.throwIfAborted()
    const source = 'ground.syslog'
    result.business_context = { site_id: site, device_id: query.mr_id, source_id: source, context_source: 'unavailable' }
    const diagnostic = logs.diagnostics
    const reason = diagnostic?.no_data_reason
    if (reason === 'RAW_FILE_MISSING' || reason === 'ARCHIVE_MEMBER_MISSING') result.source_status = '原始日志文件缺失'
    else if (diagnostic?.data_availability === 'CORRUPT') result.source_status = '原始日志无法读取或校验失败'
    else if (diagnostic?.malformed_record_count) result.source_status = '部分原始日志解析失败'
    else if (reason === 'NO_REGISTERED_FILES' || reason === 'SUMMARY_ONLY') result.source_status = '查询范围没有登记的原始采集文件'
    else if (!logs.items.length) result.source_status = '当前筛选没有日志'
    for (const row of logs.items) {
      const timestamp = parseUtcDateTime(row.receive_time)?.toISOString()
      if (!timestamp) continue
      const ref = row.raw_file_id && row.raw_line_number != null ? JSON.stringify([row.raw_file_id, row.archive_entry, row.raw_line_number]) : undefined
      const identity = ref || JSON.stringify([site, row.source_ip, row.global_receive_sequence, timestamp, row.raw_text])
      const severity = /emerg|alert|crit|error|^([0-3])$/i.test(row.severity) ? 'error' : /warn|^4$/i.test(row.severity) ? 'warning' : 'info'
      result.events.push({
        event_id: identity, timestamp, event_type: row.event_type || 'syslog', label: row.event_type || row.raw_text,
        source_id: source, severity, time_semantic: 'receive_time', raw_ref: ref,
        details: {
          device_id: row.device_uuid, mr_name: row.mr_name, mr_role: row.mr_role, train_id: row.train_id,
          train_no: row.train_no, station: row.station, ap_id: row.peer_ap_id, source_ip: row.source_ip,
          parse_status: row.parse_status, raw_file_status: row.raw_file_status, message: row.raw_text,
        },
      })
    }
    const more = logs.total_exact === false ? logs.items.length === logs.page_size : page * logs.page_size < logs.total
    result.page_info = { count: logs.items.length, total: logs.total }
    result.truncated = more || Boolean(diagnostic?.truncated)
    result.next_cursor = more && page < 200 ? String(page + 1) : null
    if (more && page >= 200) {
      result.source_status = [result.source_status, '已达到 Syslog 分页读取上限，当前结果仍有未读取记录'].filter(Boolean).join(' · ')
    }
    return result
  },
}
