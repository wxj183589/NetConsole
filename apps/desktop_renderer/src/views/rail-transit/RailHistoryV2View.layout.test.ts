import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const source = readFileSync(new URL('./RailHistoryV2View.vue', import.meta.url), 'utf8')

describe('history V2 compact workspace layout contract', () => {
  it('keeps resource management out of the history replay object model', () => {
    expect(source).not.toContain("{ key: 'ac'")
    expect(source).not.toContain("{ key: 'ap'")
    expect(source).not.toContain('aria-label="AC 设备"')
    expect(source).not.toContain('aria-label="FIT-AP 设备"')
    expect(source).not.toContain('createAcApHistoryAdapter')
  })

  it('removes repeated intro and two-row query containers', () => {
    expect(source).toContain('<V2PageHeader title="历史数据分析"')
    expect(source).toContain('<V2QueryToolbar label="历史查询工具栏"')
    expect(source).not.toContain('class="v2-intro"')
    expect(source).not.toContain('class="query-panel"')
    expect(source).not.toContain('历史数据分析 V2 · D0.1.1')
  })

  it('keeps all time presets behind one compact picker and keeps live controls visible', () => {
    expect(source).toContain(':visible="timeRangeOpen && activeTab === item.key"')
    expect(source).toContain('@update:visible="timeRangeOpen = $event"')
    expect(source).toContain('class="time-range-options"')
    expect(source).toContain('value="history"')
    expect(source).toContain('value="live"')
    expect(source).toContain('<V2StatusStrip v-if="result"')
  })

  it('cancels an active Live poll on pause and resumes polling from the selected session', () => {
    expect(source).toContain("import { SingleFlightPoller } from './singleFlightPoller'")
    expect(source).toContain('watch(paused, (isPaused) => {')
    expect(source).toContain('livePoller.pause()')
    expect(source).toContain('livePoller.resume()')
    expect(source).toContain('livePoller.start()')
    expect(source).toContain('signal.aborted || !currentRequest.isCurrent()')
    expect(source).not.toContain('setInterval(() => { void pollLiveMetrics() }, 10_000)')
    expect(source).toMatch(/stopLivePolling\(\)\s+stopReplay\(\)/)
  })

  it('invalidates in-flight work and clears page timers when the History view is disposed', () => {
    expect(source).toMatch(/onBeforeUnmount\(\(\) => \{\s+pageDisposed = true\s+nativeImportedQuickPingRequest\?\.abort\(\)\s+queryRequest\.cancel\(\)\s+mrSessionRequest\?\.abort\(\)\s+fleetTargetsRequest\?\.abort\(\)\s+stopLivePolling\(\)\s+stopReplay\(\)\s+\}\)/)
    expect(source).toContain('function stopLivePolling(): void')
    expect(source).toContain('function stopReplay(): void')
    expect(source).toContain('if (currentRequest.isCurrent()) loading.value = false')
  })

  it('keeps metric management and event details compact', () => {
    expect(source).toContain('class="metric-picker-body"')
    expect(source).toContain('class="metric-categories"')
    expect(source).toContain('class="cursor-strip"')
    expect(source).toContain('slice((eventPage.value - 1) * 200, eventPage.value * 200)')
    expect(source).toContain('v-model:current-page="eventPage" :page-size="200"')
    expect(source).toContain('class="event-filters"')
  })

  it('uses one sticky navigator and supports Track drag ordering', () => {
    expect(source).toContain('@drag-start="trackDragSource = $event"')
    expect(source).toContain('@drop-track="dropTrack"')
    expect(source).toContain('<HistoryV2TimeNavigator v-if="result"')
  })

  it('exposes V1 imported Quick Ping summaries as a separate read-only source', () => {
    expect(source).toContain('value="imported-v1"')
    expect(source).toContain('result?.imported_quick_ping_facts?.length')
    expect(source).toContain('aria-label="V1 Quick Ping 运行汇总"')
    expect(source).toContain('aria-label="V1 Quick Ping 目标摘要"')
  })

  it('keeps archive identity bound to the active site instead of HZL10', () => {
    expect(source).toContain('activeSiteContext.value?.siteId')
    expect(source).toContain('watch([() => activeSiteContext.value?.siteId, () => activeSiteContext.value?.revision, siteContextState]')
    expect(source).toMatch(/queryRequest\.cancel\(\)\s+mrSessionRequest\?\.abort\(\)\s+fleetTargetsRequest\?\.abort\(\)\s+if \(state === 'switching'\) \{/)
    expect(source).toContain('const end = new Date()')
    expect(source).not.toContain('hzl10')
  })

  it('exposes the mature native Syslog history only in the verified V2 History workspace', () => {
    expect(source).toContain('v-model="nativeHistoryTab"')
    expect(source).toContain(`:disabled="item.key !== 'ground' && item.key !== 'mr-archive' && item.key !== 'syslog'"`)
    expect(source).toContain(`<GroundNativeHistoryPlayback v-else-if="item.key === 'syslog' && nativeHistoryTab === 'syslog'" syslog-only />`)
  })

  it('keeps native probe and imported Quick Ping consumers reachable from the V2 History source selector', () => {
    const nativeTemplate = source.match(/<el-tabs v-if="nativeProduct"[\s\S]*?<\/el-tabs>/)?.[0] || ''
    expect(nativeTemplate).toContain('v-model="nativeGroundSource"')
    expect(nativeTemplate).toContain('value="native-probes"')
    expect(nativeTemplate).toContain("<GroundNativeHistoryPlayback v-else-if=\"nativeGroundSource === 'native-probes'\" />")
    expect(nativeTemplate).toContain('value="imported-v1"')
    expect(nativeTemplate).toContain('aria-label="Imported Quick Ping run summaries"')
    expect(nativeTemplate).toContain('aria-label="Imported Quick Ping target summaries"')
    expect(nativeTemplate).toContain('aria-label="Imported Quick Ping events"')
    expect(source).toContain("createHistoryV2Adapter('ground', 'imported-v1').query(query, controller.signal)")
    expect(source).toContain('site_id: scope.siteId')
    expect(source).toContain('start_time: startTime')
    expect(source).toContain('end_time: endTime')
  })

  it('uses compact tab and page spacing without reducing track height', () => {
    expect(source).toMatch(/\.history-v2-page\{[^}]*gap:8px/)
    expect(source).toMatch(/\.history-v2-tabs :deep\(\.el-tabs__item\)\{[^}]*height:32px/)
    expect(source).toContain('.track-list{display:flex;flex-direction:column;gap:8px}')
  })
})
