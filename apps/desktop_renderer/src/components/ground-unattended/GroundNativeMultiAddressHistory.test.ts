// @vitest-environment happy-dom
import { defineComponent,h } from 'vue'
import { mount,flushPromises } from '@vue/test-utils'
import { expect,it,vi } from 'vitest'
import GroundNativeMultiAddressHistory from './GroundNativeMultiAddressHistory.vue'
import type { HistorySelection } from '../../api/v2IntegerHistoryIndex'
import type { MappedSyslogFact } from '../../api/v2CopySyslogHistory'
import * as platformRuntime from '../../platform/runtime'
const request=vi.hoisted(()=>vi.fn())
const logs=vi.hoisted(()=>vi.fn())
const mesh=vi.hoisted(()=>vi.fn())
const chartProof=vi.hoisted(()=>vi.fn())
const download=vi.hoisted(()=>vi.fn())
vi.mock('../../platform/runtime',async original=>({...await original<typeof import('../../platform/runtime')>(),downloadBackendResource:download}))
vi.mock('./nativeHistoryPageProbeEvidence',()=>({verifyPageProbeChart:chartProof}))
vi.mock('../../api/v2NativeMrHistory',async original=>({...await original<typeof import('../../api/v2NativeMrHistory')>(),getNativeMrHistory:mesh}))
vi.mock('../../api/v2CopySyslogHistory',async original=>({...await original<typeof import('../../api/v2CopySyslogHistory')>(),getEnrolledSyslogHistory:logs}))
vi.mock('../../api/v2IntegerHistoryIndex',async original=>({...await original<typeof import('../../api/v2IntegerHistoryIndex')>(),getIntegerHistoryIndex:request}))
const button=defineComponent({props:{disabled:Boolean},emits:['click'],setup(props,{slots,emit}){return()=>h('button',{disabled:props.disabled,onClick:()=>emit('click')},slots.default?.())}})
const binding={siteId:'19',launchId:'a'.repeat(32),kind:'HEARTBEAT' as const,deviceId:'17',from:'2026-12-21T00:00:00.000Z',before:'2026-12-22T00:00:00.000Z'}
const targets=[{...binding,addressId:'13',role:'BACKUP' as const,name:'A',address:'10.0.0.3'},{...binding,addressId:'14',role:'PRIMARY' as const,name:'A',address:'10.0.0.4'}]

it('clears evidence from the previous observation before opening details for another address', async () => {
  request.mockReset().mockImplementation(async (selection: HistorySelection) => ({
    items: [{ run_id: 1, session_id: null, sequence: 1, task_id: null, capture_launch_id: null,
      source_id: 4, generation_id: 5, device_id: 17, address_id: Number(selection.addressId), role: selection.role,
      received_at: binding.from, received_utc: binding.from }],
    has_more: false, next_cursor: null,
  }))
  const actions: string[] = []
  const wrapper = mount(GroundNativeMultiAddressHistory, {
    props: { targets },
    attrs: {
      onClearDetail: () => actions.push('clear'),
      onDetail: (_row: unknown, selection: HistorySelection) => actions.push('detail ' + selection.addressId),
      onNearby: (_row: unknown, selection: HistorySelection) => actions.push('nearby ' + selection.addressId),
    },
    global: { stubs: { ElButton: button } },
  })
  try {
    await flushPromises()
    actions.length = 0
    const [backup, primary] = wrapper.findAll('ol > li')
    await backup!.findAll('button')[0]!.trigger('click')
    await backup!.findAll('button')[1]!.trigger('click')
    await primary!.findAll('button')[1]!.trigger('click')
    await backup!.findAll('button')[0]!.trigger('click')
    expect(actions).toEqual(['clear', 'detail 13', 'nearby 13', 'clear', 'nearby 14', 'clear', 'detail 13'])
    expect(wrapper.get('ol > li.focused').text()).toContain('10.0.0.3')
  } finally { wrapper.unmount() }
})

it('retains all equal-time observations across bounded lane pages and does not advance on another lane failure',async()=>{
  let fail=true
  request.mockImplementation(async (selection:HistorySelection,options:{after?:{sequence:number}})=>{
    const lane=selection.addressId==='13'?1:2
    if(options.after&&lane===1&&fail)throw new Error('read failed')
    const seq=options.after?33:1
    const count=options.after?1:32
    const items=Array.from({length:count},(_,i)=>({run_id:lane,session_id:null,sequence:seq+i,task_id:null,capture_launch_id:null,
      source_id:4,generation_id:5,device_id:17,address_id:Number(selection.addressId),role:selection.role,
      received_utc:binding.from,received_at:binding.from}))
    return {items,has_more:!options.after,next_cursor:options.after?null:{received_utc:binding.from,collection_id:lane,sequence:32}}
  })
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets},global:{stubs:{ElButton:button}}})
  await flushPromises()
  const next=()=>wrapper.findAll('button').find(b=>['下一页','重试当前读取'].includes(b.text()))!
  expect(wrapper.findAll('li')).toHaveLength(32)
  expect(wrapper.text()).toContain('第 1 页')
  expect(wrapper.findAll('li').every(r=>r.text().includes('10.0.0.3'))).toBe(true)
  await next().trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('未跳过任何地址')
  expect(wrapper.get('[data-testid="ground-multi-history-failed-targets"]').text()).toContain('Heartbeat · A · 10.0.0.3')
  expect(wrapper.text()).not.toContain('read failed')
  expect(wrapper.text()).toContain('第 1 页')
  expect(wrapper.findAll('li')).toHaveLength(32)
  fail=false
  await next().trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('第 2 页')
  expect(wrapper.findAll('li')).toHaveLength(32)
  expect(wrapper.findAll('li')[0]!.text()).toContain('10.0.0.3')
  expect(wrapper.findAll('li').slice(1).every(r=>r.text().includes('10.0.0.4'))).toBe(true)
  await next().trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('第 3 页')
  expect(wrapper.findAll('li')).toHaveLength(2)
  expect(wrapper.findAll('li').every(r=>r.text().includes('10.0.0.4'))).toBe(true)
  expect(next().attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

it('clears failure and cancellation when all replay targets are removed',async()=>{
  request.mockReset().mockRejectedValueOnce(new Error('read failed'))
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets},global:{stubs:{ElButton:button}}})
  try {
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('未跳过任何地址')
    await wrapper.setProps({targets:[]})
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ground-multi-history-failed-targets"]').exists()).toBe(false)

    let rejectLate!:(error:Error)=>void
    request.mockImplementationOnce(()=>new Promise((_resolve,reject)=>{rejectLate=reject}))
    await wrapper.setProps({targets})
    const signal=request.mock.calls.at(-1)![1].signal as AbortSignal
    expect(wrapper.text()).toContain('停止多地址查询')
    await wrapper.setProps({targets:[]})
    expect(signal.aborted).toBe(true)
    rejectLate(new Error('late response'));await flushPromises()
    expect(wrapper.text()).not.toContain('查询已停止')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="native-replay-clock"]').exists()).toBe(false)
    expect(wrapper.emitted('clearDetail')).toHaveLength(4)
  } finally {wrapper.unmount()}
})

it('interleaves verified nanosecond Syslog with probe milliseconds and never labels logs with a historical address role',async()=>{
  const base={session_id:6,run_id:null,sequence:0,task_id:8,capture_launch_id:binding.launchId,source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP'}
  const stamp='2026-12-21T00:00:00.123Z'
  request.mockResolvedValue({items:[{...base,received_utc:stamp,received_at:stamp}],has_more:false,next_cursor:null})
  const ns=BigInt(Date.parse(stamp))*1_000_000n
  const raw={device_id:17,address_id:13,session_id:9,raw_stream_id:3,run_id:1,segment_id:1,transport:'TCP',source_ip:'10.0.0.3',origin:'MACHINE_RETURN',mapping_state:'MAPPED',
    source_port:514,parse_state:'PARSED',format:'RFC5424',priority:1,reported_time_text:'设备钟',device_time_with_offset:null,message:'实际切换'}
  logs.mockResolvedValue({items:[{...raw,sequence:1,received_ns:String(ns-1n)},{...raw,sequence:2,received_ns:String(ns+1n)}],has_more:false,next_cursor:null})
  const probe={...targets[0]!,kind:'QUICK_PING' as const},log={...targets[0]!,kind:'SYSLOG' as const}
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[probe,log]},global:{stubs:{ElButton:button,ElSlider:true,ElSelect:true,ElOption:true,V2SyslogRadioEventCell:true}}})
  await flushPromises()
  const rows=wrapper.findAll('li')
  expect(rows.map(row=>row.text())).toEqual([expect.stringContaining('实际切换'),expect.stringContaining('快速 Ping'),expect.stringContaining('实际切换')])
  expect(rows[0]!.text()).toContain('其他电脑回传')
  expect(rows[0]!.text()).not.toContain('备用管理地址')
  expect(rows[0]!.text()).toContain('.122999999')
  expect(rows[2]!.text()).toContain('.123000001')
  expect(logs).toHaveBeenCalledWith(expect.not.objectContaining({role:expect.anything()}),expect.objectContaining({limit:32}))
  const markers=wrapper.findAll<HTMLButtonElement>('button.navigator-event')
  expect(markers).toHaveLength(3)
  expect(markers[1]!.element.style.left).toBe(markers[2]!.element.style.left)
  const clock=()=>wrapper.get('[data-testid="native-replay-clock"]').text()
  await markers[2]!.trigger('click')
  expect(wrapper.get('li.focused').text()).toContain('.123000001')
  expect(clock()).toContain('3 / 3 条观测')
  await markers[1]!.trigger('click')
  expect(wrapper.get('li.focused').text()).toContain('快速 Ping')
  expect(clock()).toContain('2 / 3 条观测')
  await rows[1]!.findAll('button')[0]!.trigger('click')
  expect(wrapper.emitted('detail')?.[0]?.[1]).toMatchObject({kind:'QUICK_PING',addressId:'13',role:'BACKUP'})
  await rows[1]!.findAll('button')[1]!.trigger('click')
  expect(wrapper.emitted('nearby')?.[0]?.[1]).toMatchObject({kind:'QUICK_PING',addressId:'13',role:'BACKUP'})
  wrapper.unmount()
})

it('merges independent local and peer Mesh commands by original receive nanoseconds without fabricating transitions',async()=>{
  const base={session_id:8,run_id:null,sequence:0,task_id:9,capture_launch_id:binding.launchId,source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP'}
  const stamp='2026-12-21T00:00:00.123Z',ns=BigInt(Date.parse(stamp))*1_000_000n
  request.mockResolvedValue({items:[{...base,received_utc:stamp,received_at:stamp}],has_more:false,next_cursor:null})
  mesh.mockImplementation(async (_selection,options)=>({items:[{received_ns:String(ns+(options.peer?-1n:1n)),task_id:1,session_id:2,source_id:options.peer?20:4,generation_id:5,
    observed_address:'10.0.0.3',...(options.peer?{terminal_at_ns:String(ns+1_000_000_000n)}:{}),
    observations:[{ordinal:1,peer_name:'真实AP',peer_mac:'01:02:03:04:05:06',reported_link_state:'CONNECTED',rssi:-41,bssid:'abc',interface:'wlan1',radio_mode:'mesh',reported_online_time:'30'}]}],has_more:false,next_cursor:null}))
  const probe={...targets[0]!,kind:'QUICK_PING' as const},local={...targets[0]!,kind:'MR_MESH_LINK' as const,peer:false},peer={...local,peer:true}
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[probe,local,peer]},global:{stubs:{ElButton:button,HistoryV2TimeNavigator:true,V2SyslogRadioEventCell:true}}})
  await flushPromises()
  const rows=wrapper.findAll('li')
  expect(rows.map(row=>row.text())).toEqual([expect.stringContaining('其他电脑回传 MR'),expect.stringContaining('快速 Ping'),expect.stringContaining('本机 MR')])
  expect(rows[0]!.text()).toContain('.122999999')
  expect(rows[2]!.text()).toContain('.123000001')
  expect(rows[0]!.text()).not.toContain('CONNECTED')
  await rows[1]!.findAll('button')[0]!.trigger('click')
  await rows[1]!.findAll('button')[1]!.trigger('click')
  expect(wrapper.emitted('detail')).toHaveLength(1)
  expect(wrapper.emitted('nearby')).toHaveLength(1)
  const clearCount = wrapper.emitted('clearDetail')!.length
  await rows[2]!.get('button').trigger('click')
  expect(wrapper.emitted('clearDetail')).toHaveLength(clearCount + 1)
  expect(wrapper.get('li.focused').text()).toContain('本机 MR')
  await rows[0]!.get('button').trigger('click')
  expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('已到达 1 / 3')
  expect(wrapper.text()).toContain('任务终态时间')
  expect(wrapper.text()).toContain('真实AP')
  expect(wrapper.text()).toContain('CONNECTED')
  expect(mesh).toHaveBeenCalledWith(expect.objectContaining({deviceId:'17',addressId:'13',role:'BACKUP'}),expect.objectContaining({operation:'MR_MESH_LINK',peer:false}))
  expect(mesh).toHaveBeenCalledWith(expect.objectContaining({deviceId:'17',addressId:'13',role:'BACKUP'}),expect.objectContaining({operation:'MR_MESH_LINK',peer:true}))
  wrapper.unmount()
})

it.each(['UTF-8', 'GB18030'] as const)('reads and saves the selected %s local MR command by its original task, session and receipt', async (encoding) => {
  const local = { ...targets[0]!, kind: 'MR_MESH_LINK' as const, peer: false }
  const peer = { ...local, peer: true }
  const ns = BigInt(Date.parse(binding.from)) * 1_000_000n
  const previewLimit = 64 * 1024
  const payload = encoding === 'UTF-8' ? new TextEncoder().encode('original second command')
    : new Uint8Array(previewLimit + 1).fill(0x41)
  if (encoding === 'GB18030') {
    // GB18030 for 测试中, with the final character split at the preview limit.
    payload.set([0xb2, 0xe2, 0xca, 0xd4, 0xd6, 0xd0], previewLimit - 5)
  }
  const expectedPreviewEnd = encoding === 'UTF-8' ? 'original second command'
    : '测试\n【仅显示前 64 KiB，完整原始响应已核证】'
  const tampered = payload.slice()
  tampered[tampered.length - 1] = tampered[tampered.length - 1]! ^ 1
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', payload)),
    byte => byte.toString(16).padStart(2, '0')).join('')
  const observed = {
    site_id: Number(binding.siteId), device_id: Number(binding.deviceId), address_id: Number(local.addressId),
    historical_role: local.role, origin: 'NATIVE_CAPTURE', source_id: 4, generation_id: 7,
    observed_address: local.address, raw_sha256: digest,
    observations: [{ ordinal: 1, peer_name: 'AP', peer_mac: '01:02:03:04:05:06',
      reported_link_state: 'CONNECTED', rssi: -41, bssid: 'abc', interface: 'wlan1',
      radio_mode: 'mesh', reported_online_time: '30' }],
  }
  const first = { ...observed, received_ns: String(ns + 1n), task_id: 21, session_id: 31,
    raw_receipt_sha256: 'a'.repeat(64), original_receipt_sha256: 'a'.repeat(64) }
  const second = { ...observed, received_ns: String(ns + 2n), task_id: 22, session_id: 32,
    raw_receipt_sha256: 'b'.repeat(64), original_receipt_sha256: 'b'.repeat(64) }
  const incomplete = { ...second, received_ns: String(ns + 3n), task_id: 23, original_receipt_sha256: undefined }
  const returned = { ...second, received_ns: String(ns + 4n), task_id: 24 }
  mesh.mockImplementation(async (_selection, options) => ({
    items: options.peer ? [returned] : [first, second, incomplete], has_more: false, next_cursor: null,
  }))
  const rawResponse = (body: Uint8Array<ArrayBuffer>, receipt: string) => new Response(body, {
    headers: { 'cache-control': 'no-store', 'x-netconsole-raw-receipt-sha256': receipt,
      'x-netconsole-raw-payload-sha256': digest },
  })
  let resolveFirst!: (response: Response) => void
  const fetchRaw = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>()
    .mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
    .mockResolvedValueOnce(rawResponse(tampered, second.raw_receipt_sha256))
    .mockResolvedValueOnce(rawResponse(payload, second.raw_receipt_sha256))
  vi.stubGlobal('fetch', fetchRaw)
  download.mockReset().mockResolvedValueOnce({ status: 'cancelled' }).mockResolvedValueOnce({ status: 'saved' })
  const wrapper = mount(GroundNativeMultiAddressHistory, { props: { targets: [local, peer] },
    global: { stubs: { ElButton: button, HistoryV2TimeNavigator: true } } })
  const read = '[data-testid="multi-mr-raw-read"]', save = '[data-testid="multi-mr-raw-save"]'
  const preview = '[data-testid="multi-mr-raw-preview"]'
  const exactQuery = (session: number, receipt: string) => ({
    site_id: binding.siteId, requested_launch_id: binding.launchId, device_id: binding.deviceId,
    address_id: local.addressId, role: local.role, session_id: String(session), receipt_sha256: receipt,
  })
  try {
    await flushPromises()
    const [older, newer, unverified, peerRow] = wrapper.findAll('ol > li')
    expect(fetchRaw).not.toHaveBeenCalled()
    expect(download).not.toHaveBeenCalled()
    await older!.get('button').trigger('click')
    await wrapper.get(read).trigger('click')
    const [path, requestOptions] = fetchRaw.mock.calls[0]!
    const url = new URL(String(path), 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/history-index/mr-mesh/21/result/raw')
    expect(Object.fromEntries(url.searchParams)).toEqual(exactQuery(first.session_id, first.raw_receipt_sha256))

    await newer!.get('button').trigger('click')
    expect(requestOptions?.signal?.aborted).toBe(true)
    resolveFirst(rawResponse(payload, first.raw_receipt_sha256))
    await flushPromises()
    expect(wrapper.find(preview).exists()).toBe(false)
    await wrapper.get(read).trigger('click')
    await expect.poll(() => wrapper.findAll('[role="alert"]')[0]?.text()).toContain('核证失败')
    expect(wrapper.find(preview).exists()).toBe(false)
    await wrapper.get(read).trigger('click')
    await expect.poll(() => wrapper.findAll(preview)[0]?.text().slice(-expectedPreviewEnd.length)).toBe(expectedPreviewEnd)
    const secondRead = new URL(String(fetchRaw.mock.calls[2]?.[0]), 'http://localhost')
    expect(secondRead.pathname).toBe('/api/v2/integer/history-index/mr-mesh/22/result/raw')
    expect(Object.fromEntries(secondRead.searchParams)).toEqual(exactQuery(second.session_id, second.raw_receipt_sha256))

    await wrapper.get(save).trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('已取消保存。')
    await wrapper.get(save).trigger('click'); await flushPromises()
    expect(download).toHaveBeenCalledTimes(2)
    expect(download).toHaveBeenLastCalledWith(expect.objectContaining({
      apiPath: '/api/v2/integer/history-index/mr-mesh/22/result/raw',
      query: exactQuery(second.session_id, second.raw_receipt_sha256),
    }))
    expect(wrapper.text()).toContain('完整原始回显已保存。')

    await unverified!.get('button').trigger('click')
    expect(wrapper.find(read).exists()).toBe(false)
    expect(wrapper.find(preview).exists()).toBe(false)
    await peerRow!.get('button').trigger('click')
    expect(wrapper.find(save).exists()).toBe(false)
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})

const syslogRead = '[data-testid="multi-syslog-raw-read"]'
const syslogPreview = '[data-testid="multi-syslog-raw-preview"]'
const syslogSave = '[data-testid="multi-syslog-raw-save"]'
const syslogNotice = '[data-testid="multi-syslog-raw-save-status"]'
const syslogTargets = targets.map(target => ({ ...target, kind: 'SYSLOG' as const }))

async function syslogRawFixture() {
  const message = '<34>Dec 21 08:00:00 switch original Syslog'
  const bytes = new TextEncoder().encode(message)
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
  const sha256 = Array.from(hash, byte => byte.toString(16).padStart(2, '0')).join('')
  const receipt = 'a'.repeat(64)
  const ns = BigInt(Date.parse(binding.from)) * 1_000_000n
  const log = (address: number, sequence: number, offset: number): MappedSyslogFact => ({
    run_id: 41, segment_id: address, session_id: '9007199254740993', raw_stream_id: address,
    sequence, received_ns: String(ns + BigInt(offset)), device_id: 17, address_id: address,
    mapping_state: 'MAPPED', source_ip: address === 13 ? '10.0.0.3' : '10.0.0.4', source_port: 514,
    transport: 'TCP', parse_state: 'PARSED', format: 'rfc3164', priority: 34, message: 'Syslog fact',
    reported_time_text: null, device_time_with_offset: null, origin: address === 13 ? 'NATIVE_CAPTURE' : 'MACHINE_RETURN',
    raw_evidence: { size: bytes.length, sha256, segment_receipt_sha256: receipt },
  })
  const response = (tampered = false) => {
    const payload = bytes.slice()
    if (tampered) payload[0] = 0
    return new Response(payload, { headers: {
      'cache-control': 'no-store', 'content-type': 'application/octet-stream',
      'x-netconsole-raw-payload-sha256': sha256, 'x-netconsole-raw-receipt-sha256': receipt,
    } })
  }
  return { log, message, response, sha256, receipt, bytes }
}

it('uses each multi-address Syslog lane cursor for Raw in the merged page and saves only the verified selected row', async () => {
  const { log, message, response, sha256, receipt, bytes } = await syslogRawFixture()
  const firstPage = (address: number, offset: number) => Array.from({ length: 32 }, (_, i) => log(address, i + 1, offset + i))
  const firstA = firstPage(13, 1), firstB = firstPage(14, 101)
  const secondA = log(13, 33, 201), nextA = log(13, 34, 202), secondB = log(14, 33, 301)
  const endOf = (page: MappedSyslogFact[]) => {
    const { received_ns, session_id, raw_stream_id, sequence } = page.at(-1)!
    return { received_ns, session_id, raw_stream_id, sequence }
  }
  const cursorA = endOf(firstA), cursorB = endOf(firstB)
  logs.mockReset().mockImplementation(async (selection, { after }) => {
    const isA = selection.addressId === '13'
    const cursor = isA ? cursorA : cursorB
    if (!after) return { items: isA ? firstA : firstB, has_more: true, next_cursor: cursor }
    expect(after).toEqual(cursor)
    return { items: isA ? [secondA, nextA] : [secondB], has_more: false, next_cursor: null }
  })
  const runtime = platformRuntime.getRuntimeConfig()
  const host = vi.spyOn(platformRuntime, 'getRuntimeConfig').mockReturnValue({ ...runtime, hostType: 'electron' })
  const fetchRaw = vi.fn().mockResolvedValueOnce(response(true)).mockResolvedValueOnce(response()).mockResolvedValueOnce(response())
  vi.stubGlobal('fetch', fetchRaw)
  download.mockReset().mockResolvedValueOnce({ status: 'cancelled' }).mockRejectedValueOnce(new Error('save failed')).mockResolvedValueOnce({ status: 'saved' })
  const wrapper = mount(GroundNativeMultiAddressHistory, { props: { targets: syslogTargets }, global: { stubs: { ElButton: button, HistoryV2TimeNavigator: true } } })
  const queryOf = (index: number) => {
    const url = new URL(String(fetchRaw.mock.calls[index]?.[0]), 'http://localhost')
    expect(url.pathname).toBe('/api/v2/integer/history-index/syslog-facts')
    return Object.fromEntries(url.searchParams)
  }
  try {
    await flushPromises()
    const next = async () => { await wrapper.findAll('button').find(item => item.text() === '下一页')!.trigger('click'); await flushPromises() }
    await next(); await next()
    expect(wrapper.text()).toContain('第 3 页')
    const [rowA, sameReceiptRow, rowB] = wrapper.findAll('ol > li')
    expect(wrapper.findAll('ol > li')).toHaveLength(3)
    expect(wrapper.find(syslogSave).exists()).toBe(false)
    const read = (row: typeof rowA) => row!.get(syslogRead).trigger('click')
    await read(rowA)
    await expect.poll(() => rowA!.find('[role="alert"]').exists()).toBe(true)
    expect(wrapper.find(syslogSave).exists()).toBe(false)
    await read(rowA)
    await expect.poll(() => rowA!.find(syslogPreview).text()).toBe(message)
    expect(queryOf(1)).toMatchObject({ address_id: '13', after_received_ns: cursorA.received_ns,
      after_raw_stream_id: '13', after_sequence: '32', raw_sequence: '33', segment_receipt_sha256: receipt })

    const markers = wrapper.getComponent({ name: 'HistoryV2TimeNavigator' })
    markers.vm.$emit('select-event', markers.props('events')[1].event_id)
    await flushPromises()
    expect(sameReceiptRow!.find(syslogPreview).exists()).toBe(false)
    expect(wrapper.find(syslogSave).exists()).toBe(false)
    expect(download).not.toHaveBeenCalled()

    await read(rowB)
    await expect.poll(() => rowB!.find(syslogPreview).text()).toBe(message)
    const queryB = queryOf(2)
    expect(queryB).toEqual({ site_id: '19', requested_launch_id: binding.launchId, device_id: '17', address_id: '14',
      received_from_ns: '1797811200000000000', received_before_ns: '1797897600000000000', limit: '32',
      after_received_ns: cursorB.received_ns, after_session_id: cursorB.session_id,
      after_raw_stream_id: '14', after_sequence: '32', raw_run_id: '41', raw_segment_id: '14', raw_session_id: secondB.session_id,
      raw_stream_id: '14', raw_sequence: '33', raw_received_ns: secondB.received_ns, raw_origin: 'MACHINE_RETURN',
      raw_sha256: sha256, segment_receipt_sha256: receipt })
    const save = async () => { await rowB!.get(syslogSave).trigger('click'); await flushPromises() }
    await save()
    expect(rowB!.get(syslogNotice).text()).toBe('已取消保存 Syslog 原始报文。')
    await save()
    expect(rowB!.get(syslogNotice).text()).toBe('Syslog 原始报文保存失败，可重试。')
    await save()
    expect(rowB!.get(syslogNotice).text()).toBe('已核验并保存所选 Syslog 原始报文。')
    expect(download).toHaveBeenCalledTimes(3)
    expect(download).toHaveBeenLastCalledWith({ apiPath: '/api/v2/integer/history-index/syslog-facts', query: queryB,
      suggestedName: 'NetConsole-V2-Syslog-41-9007199254740993-14-33.raw', expectedSizeBytes: bytes.length, expectedSha256: sha256 })
  } finally { wrapper.unmount(); host.mockRestore(); vi.unstubAllGlobals() }
})

it.each([
  { change: 'page', saving: false }, { change: 'site', saving: false }, { change: 'time window', saving: false },
  { change: 'page', saving: true }, { change: 'site', saving: true }, { change: 'time window', saving: true },
])('drops stale multi-address Syslog evidence after $change changes (saving=$saving)', async ({ change, saving }) => {
  const { log, message, response } = await syslogRawFixture()
  const items = Array.from({ length: 32 }, (_, i) => log(13, i + 1, i + 1))
  const { received_ns, session_id, raw_stream_id, sequence } = items.at(-1)!
  logs.mockReset().mockResolvedValueOnce({ items, has_more: true, next_cursor: { received_ns, session_id, raw_stream_id, sequence } })
    .mockResolvedValue({ items: [], has_more: false, next_cursor: null })
  const runtime = platformRuntime.getRuntimeConfig()
  const host = vi.spyOn(platformRuntime, 'getRuntimeConfig').mockReturnValue({ ...runtime, hostType: 'electron' })
  let finishPreview!: (value: Response) => void
  const fetchRaw = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>()
  if (saving) fetchRaw.mockResolvedValueOnce(response())
  else fetchRaw.mockImplementationOnce(() => new Promise(resolve => { finishPreview = resolve }))
  vi.stubGlobal('fetch', fetchRaw)
  let finishSave!: (value: { status: 'saved' }) => void
  download.mockReset().mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
  const wrapper = mount(GroundNativeMultiAddressHistory, { props: { targets: [syslogTargets[0]!] }, global: { stubs: { ElButton: button, HistoryV2TimeNavigator: true } } })
  try {
    await flushPromises()
    await wrapper.findAll(syslogRead)[0]!.trigger('click')
    if (saving) {
      await expect.poll(() => wrapper.find(syslogPreview).text()).toBe(message)
      await wrapper.get(syslogSave).trigger('click'); await flushPromises()
      expect(download).toHaveBeenCalledOnce()
    }
    if (change === 'page') await wrapper.findAll('button').find(item => item.text() === '下一页')!.trigger('click')
    else if (change === 'site') await wrapper.setProps({ targets: [{ ...syslogTargets[0]!, siteId: '20', launchId: 'b'.repeat(32) }] })
    else wrapper.getComponent({ name: 'HistoryV2TimeNavigator' }).vm.$emit('update:viewport',
      { start_time: '2026-12-21T00:00:00.001Z', end_time: binding.before })
    await flushPromises()
    if (saving) finishSave({ status: 'saved' })
    else {
      expect(fetchRaw.mock.calls[0]?.[1]?.signal?.aborted).toBe(true)
      finishPreview(response())
    }
    await flushPromises()
    expect(wrapper.find(syslogPreview).exists()).toBe(false)
    expect(wrapper.find(syslogSave).exists()).toBe(false)
    expect(wrapper.find(syslogNotice).exists()).toBe(false)
  } finally { wrapper.unmount(); host.mockRestore(); vi.unstubAllGlobals() }
})

it('resumes across midnight at the exact first nanosecond of the next address page and preserves unparsed logs', async () => {
  const start = '2026-12-21T23:59:59.999Z', midnight = '2026-12-22T00:00:00.000Z', end = '2026-12-22T00:00:00.001Z'
  const ns = BigInt(Date.parse(midnight)) * 1_000_000n
  const logTargets = targets.map(target => ({ ...target, kind: 'SYSLOG' as const, from: start, before: end }))
  logs.mockReset().mockImplementation(async (selection, options) => {
    const tail = selection.addressId === '14', count = tail ? 2 : 32
    expect(options.after).toBeUndefined()
    expect([selection.from, selection.before]).toEqual([start, end])
    return { items: Array.from({ length: count }, (_, index) => ({
      device_id: 17, address_id: Number(selection.addressId), session_id: 9, raw_stream_id: tail ? 4 : 3,
      run_id: 1, segment_id: 1, source_port: 514, mapping_state: 'MAPPED',
      sequence: index + 1, received_ns: String(ns + BigInt(tail ? index + 1 : index - 32)),
      source_ip: tail ? '10.0.0.4' : '10.0.0.3', transport: 'TCP', origin: 'NATIVE_CAPTURE',
      parse_state: tail ? 'UNINTERPRETED' : 'PARSED', format: tail ? null : 'rfc3164',
      priority: tail ? null : 13, message: tail ? null : '跨日前日志', reported_time_text: null,
      device_time_with_offset: null, radio_event: null,
    })), has_more: false, next_cursor: null }
  })
  const wrapper = mount(GroundNativeMultiAddressHistory, { props: { targets: logTargets }, global: {
    stubs: { ElButton: button, HistoryV2TimeNavigator: true, V2SyslogRadioEventCell: true },
  } })
  try {
    await flushPromises()
    expect(wrapper.findAll('li')).toHaveLength(32)
    await wrapper.findAll('button').find(item => item.text() === '下一页')!.trigger('click'); await flushPromises()
    const observations = wrapper.findAll('li')
    expect(observations.map(row => row.text())).toEqual([
      expect.stringContaining('.000000001'), expect.stringContaining('.000000002'),
    ])
    expect(observations.every(row => row.text().includes('10.0.0.4') && row.text().includes('未解析'))).toBe(true)
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('已到达 1 / 2')
  } finally { wrapper.unmount() }
})

it('exports only the explicitly selected Mesh lane over the current zoom window, and suppresses stale completion',async()=>{
  const local={...targets[0]!,kind:'MR_MESH_LINK' as const,peer:false}
  const returned={...targets[1]!,kind:'AC_MESH_LINK' as const,peer:true}
  const log={...targets[0]!,kind:'SYSLOG' as const}
  mesh.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  logs.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  let finish!:(result:{status:string})=>void
  download.mockReset().mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve})).mockResolvedValueOnce({status:'cancelled'})
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[local,returned,log]},global:{stubs:{ElButton:button,HistoryV2TimeNavigator:true}}})
  try{
    await flushPromises()
    const source=()=>wrapper.get('[data-testid="history-export-source"]')
    const action=()=>wrapper.findAll('button').find(item=>item.text()==='导出此来源的时间窗口')!
    const nav=wrapper.findComponent({name:'HistoryV2TimeNavigator'})
    expect(source().findAll('option').map(option=>option.text())).toEqual([
      '请选择一个来源',expect.stringContaining('本机 · #17/13 · BACKUP'),expect.stringContaining('其他电脑回传 · #17/14 · PRIMARY'),expect.stringContaining('Syslog · A · 10.0.0.3 · #17/13 · BACKUP'),
    ])
    expect(action().attributes('disabled')).toBeDefined()
    expect(download).not.toHaveBeenCalled()
    const zoom={start_time:'2026-12-21T02:00:00.000Z',end_time:'2026-12-21T03:00:00.000Z'}
    nav.vm.$emit('update:viewport',zoom);await flushPromises()
    await source().setValue('1');await action().trigger('click');await flushPromises()
    expect(download).toHaveBeenLastCalledWith(expect.objectContaining({apiPath:'/api/v2/integer/history-index/mesh-observation-export',query:{
      site_id:binding.siteId,requested_launch_id:binding.launchId,device_id:'17',address_id:'14',role:'PRIMARY',
      from_at:zoom.start_time,before_at:zoom.end_time,operation:'AC_MESH_LINK',origin:'MACHINE_RETURN',format:'json',
    }}))
    nav.vm.$emit('update:viewport',{start_time:binding.from,end_time:binding.before});await flushPromises()
    finish({status:'saved'});await flushPromises()
    expect(wrapper.find('[data-testid="multi-history-export-status"]').exists()).toBe(false)
    await source().setValue('0');await action().trigger('click');await flushPromises()
    expect(download).toHaveBeenLastCalledWith(expect.objectContaining({query:expect.objectContaining({
      address_id:'13',role:'BACKUP',from_at:binding.from,before_at:binding.before,operation:'MR_MESH_LINK',origin:'NATIVE_CAPTURE',
    })}))
    expect(wrapper.get('[data-testid="multi-history-export-status"]').text()).toBe('已取消保存。')
    await wrapper.setProps({targets:[returned,local]})
    expect(action().attributes('disabled')).toBeDefined()
  }finally{wrapper.unmount()}
})

it('exports verified Syslog messages for one selected address in the current zoom window',async()=>{
  const logA={...targets[0]!,kind:'SYSLOG' as const}
  const logB={...targets[1]!,kind:'SYSLOG' as const}
  logs.mockResolvedValue({items:[],has_more:false,next_cursor:null})
  download.mockReset().mockResolvedValueOnce({status:'started'}).mockResolvedValueOnce({status:'saved'})
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[logA,logB]},global:{stubs:{ElButton:button,HistoryV2TimeNavigator:true}}})
  try{
    await flushPromises()
    const source=wrapper.get('[data-testid="history-export-source"]')
    const action=()=>wrapper.findAll('button').find(item=>item.text()==='导出此来源的时间窗口')!
    expect(action().attributes('disabled')).toBeDefined()
    expect(download).not.toHaveBeenCalled()
    const zoom={start_time:'2026-12-21T02:01:00.000Z',end_time:'2026-12-21T03:02:00.000Z'}
    wrapper.findComponent({name:'HistoryV2TimeNavigator'}).vm.$emit('update:viewport',zoom)
    await source.setValue('1');await action().trigger('click');await flushPromises()
    expect(download).toHaveBeenCalledTimes(1)
    expect(download).toHaveBeenCalledWith({apiPath:'/api/v2/integer/history-index/wmesh-event-export',query:{
      site_id:binding.siteId,requested_launch_id:binding.launchId,device_id:'17',address_id:'14',role:'PRIMARY',
      from_at:zoom.start_time,before_at:zoom.end_time,event_type:'SYSLOG_ALL',format:'json',
    },suggestedName:'netconsole-v2-syslog-messages.json',filters:[{name:'V2 所选地址原始日志与事实 JSON',extensions:['json']}]})
    expect(wrapper.get('[data-testid="multi-history-export-status"]').text()).toContain('尚未确认完成')
    await action().trigger('click');await flushPromises()
    expect(wrapper.get('[data-testid="multi-history-export-status"]').text()).toContain('已保存')
  }finally{wrapper.unmount()}
})

it('keeps the current Syslog read and save result when the navigator repeats the same time window', async () => {
  const syslog = { ...targets[0]!, kind:'SYSLOG' as const }
  const emptyPage={ items:[], has_more:false, next_cursor:null }
  let finishRead!:(page:typeof emptyPage)=>void
  let finishSave!:(result:{status:'saved'})=>void
  logs.mockReset().mockImplementationOnce(()=>new Promise(resolve=>{finishRead=resolve}))
  download.mockReset().mockImplementationOnce(()=>new Promise(resolve=>{finishSave=resolve}))
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[syslog]},global:{stubs:{ElButton:button}}})
  try {
    await flushPromises()
    const readSignal=logs.mock.calls[0]![1].signal as AbortSignal
    await wrapper.get('[data-testid="history-export-source"]').setValue('0')
    await wrapper.findAll('button').find(item=>item.text()==='导出此来源的时间窗口')!.trigger('click')
    await flushPromises()
    expect(download).toHaveBeenCalledTimes(1)
    wrapper.getComponent({name:'HistoryV2TimeNavigator'}).vm.$emit('update:viewport',{start_time:binding.from,end_time:binding.before})
    await flushPromises()
    expect(logs).toHaveBeenCalledTimes(1)
    expect(readSignal.aborted).toBe(false)
    finishRead(emptyPage);finishSave({status:'saved'});await flushPromises()
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.get('[data-testid="multi-history-export-status"]').text()).toContain('已保存所选地址')
  } finally {wrapper.unmount()}
})

it('exports complete Quick Ping evidence for one selected address and the zoom window independently of the page', async () => {
  const quick = { ...targets[1]!, kind:'QUICK_PING' as const }
  request.mockResolvedValue({ items:[], has_more:false, next_cursor:null })
  download.mockReset().mockResolvedValueOnce({ status:'cancelled' }).mockResolvedValueOnce({ status:'saved' })
  const wrapper = mount(GroundNativeMultiAddressHistory, {
    props:{ targets:[targets[0]!,quick] }, global:{ stubs:{ ElButton:button, HistoryV2TimeNavigator:true } },
  })
  try {
    await flushPromises()
    expect(download).not.toHaveBeenCalled()
    const zoom = { start_time:'2026-12-21T02:01:00.000Z', end_time:'2026-12-21T03:02:00.000Z' }
    wrapper.findComponent({ name:'HistoryV2TimeNavigator' }).vm.$emit('update:viewport',zoom)
    const source = wrapper.get('[data-testid="history-export-source"]')
    expect(source.findAll('option').map(option=>option.text())).toContainEqual(expect.stringContaining('快速 Ping · A · 10.0.0.4'))
    await source.setValue('1')
    expect(wrapper.text()).toContain('窗口截断任一运行时，整个导出不生成文件')
    const action = () => wrapper.findAll('button').find(item=>item.text()==='导出此来源的时间窗口')!
    const status = () => wrapper.get('[data-testid="multi-history-export-status"]').text()
    await action().trigger('click'); await flushPromises()
    expect(status()).toBe('已取消保存。')
    await action().trigger('click'); await flushPromises()
    expect(status()).toContain('已保存所选地址与时间窗口的完整快速 Ping 原始证据和三探针事实。')
    expect(download).toHaveBeenCalledTimes(2)
    const nativeRequest = download.mock.calls[0]![0]
    expect(nativeRequest).toMatchObject({
      apiPath:'/api/v2/integer/unattended/history/export',
      query:{ site_id:binding.siteId, requested_launch_id:binding.launchId, operation:'QUICK_PING',
        device_id:quick.deviceId, address_id:quick.addressId, from_at:zoom.start_time, before_at:zoom.end_time, format:'json' },
    })
    expect(nativeRequest.query).not.toHaveProperty('targets')
    expect(nativeRequest.query).not.toHaveProperty('after')
    expect(download.mock.calls[1]![0]).toEqual(nativeRequest)
  } finally { wrapper.unmount() }
})

it('exports Heartbeat Raw/Facts for the chosen address, run and zoom window', async () => {
  const selectedRun = '9007199254740993'
  const first = { ...targets[0]!, collectionId: selectedRun }
  const second = { ...targets[1]! }
  const quick = { ...targets[0]!, kind:'QUICK_PING' as const }
  request.mockResolvedValue({ items:[], has_more:false, next_cursor:null })
  download.mockReset().mockResolvedValue({ status:'saved' })
  const wrapper = mount(GroundNativeMultiAddressHistory, {
    props:{ targets:[first,second,quick] }, global:{ stubs:{ ElButton:button, HistoryV2TimeNavigator:true } },
  })
  try {
    await flushPromises()
    const source = wrapper.get('[data-testid="history-export-source"]')
    expect(source.findAll('option').map(option=>option.text())).toEqual([
      '请选择一个来源', expect.stringContaining('Heartbeat · A · 10.0.0.3'), expect.stringContaining('Heartbeat · A · 10.0.0.4'),
      expect.stringContaining('快速 Ping · A · 10.0.0.3'),
    ])
    const action = () => wrapper.findAll('button').find(item=>item.text()==='导出此来源的时间窗口')!
    expect(action().attributes('disabled')).toBeDefined()
    expect(download).not.toHaveBeenCalled()
    const zoom = { start_time:'2026-12-21T02:01:00.000Z', end_time:'2026-12-21T03:02:00.000Z' }
    wrapper.findComponent({ name:'HistoryV2TimeNavigator' }).vm.$emit('update:viewport',zoom)
    await source.setValue('0'); await action().trigger('click'); await flushPromises()
    expect(download).toHaveBeenCalledTimes(1)
    expect(download).toHaveBeenCalledWith(expect.objectContaining({
      apiPath:'/api/v2/integer/unattended/history/export',
      query:{ site_id:binding.siteId, requested_launch_id:binding.launchId, operation:'HEARTBEAT', device_id:'17',
        address_id:'13', role:first.role, collection_id:selectedRun, from_at:zoom.start_time, before_at:zoom.end_time, format:'json' },
    }))
    expect(wrapper.get('[data-testid="multi-history-export-status"]').text()).toContain('已保存')
  } finally { wrapper.unmount() }
})

it('exports complete Quick Ping for the exact selected session, role and zoom window', async () => {
  const session = '9007199254740993'
  const quick = { ...targets[1]!, kind:'QUICK_PING' as const, collectionId:session }
  request.mockReset().mockResolvedValue({ items:[], has_more:false, next_cursor:null })
  download.mockReset().mockResolvedValueOnce({ status:'cancelled' })
    .mockRejectedValueOnce(new Error('BACKEND_DOWNLOAD_FAILED')).mockResolvedValueOnce({ status:'saved' })
  const wrapper = mount(GroundNativeMultiAddressHistory, {
    props:{ targets:[targets[0]!,quick] }, global:{ stubs:{ ElButton:button, HistoryV2TimeNavigator:true } },
  })
  try {
    await flushPromises()
    const source = wrapper.get('[data-testid="history-export-source"]')
    const action = () => wrapper.findAll('button').find(item=>item.text()==='导出此来源的时间窗口')!
    const status = () => wrapper.get('[data-testid="multi-history-export-status"]').text()
    expect(action().attributes('disabled')).toBeDefined()
    expect(source.findAll('option')[2]!.text().replace(/\s+/g,' ')).toContain('快速 Ping · A · 10.0.0.4 · #17/14 · PRIMARY · 会话 #' + session)
    expect(download).not.toHaveBeenCalled()
    const zoom = { start_time:'2026-12-21T02:01:00.000Z', end_time:'2026-12-21T03:02:00.000Z' }
    wrapper.findComponent({ name:'HistoryV2TimeNavigator' }).vm.$emit('update:viewport',zoom)
    await wrapper.get('input[aria-label="回放时间游标"]').setValue('1000')
    await source.setValue('1'); await action().trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('窗口截断任一运行时，整个导出不生成文件')
    const expected = expect.objectContaining({
      apiPath:'/api/v2/integer/unattended/history/export',
      query:{ site_id:binding.siteId, requested_launch_id:binding.launchId, operation:'QUICK_PING', device_id:'17',
        address_id:'14', role:'PRIMARY', collection_id:session, from_at:zoom.start_time, before_at:zoom.end_time, format:'json' },
    })
    expect(download).toHaveBeenCalledTimes(1)
    expect(download).toHaveBeenLastCalledWith(expected)
    expect(status()).toBe('已取消保存。')
    await action().trigger('click'); await flushPromises()
    expect(download).toHaveBeenCalledTimes(2)
    expect(download).toHaveBeenLastCalledWith(expected)
    expect(status()).toBe('导出未完成，可重试。')
    await action().trigger('click'); await flushPromises()
    expect(download).toHaveBeenCalledTimes(3)
    expect(download).toHaveBeenLastCalledWith(expected)
    expect(status()).toContain('已保存所选地址与时间窗口的完整快速 Ping')
  } finally { wrapper.unmount() }
})

it('plays the actual receive-time cursor only to the verified page frontier, waits, pauses and re-queries a new window',async()=>{
  vi.useFakeTimers({toFake:['setInterval','clearInterval','performance']})
  const start=Date.parse(binding.from)
  const from=(n:number)=>new Date(start+n).toISOString()
  const makeRows=(first:number,length:number,time:number)=>Array.from({length},(_,i)=>({run_id:1,session_id:null,sequence:first+i,task_id:null,capture_launch_id:null,
    source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP',received_at:from(time),received_utc:from(time)}))
  let release!:(v:unknown)=>void
  const nextPage=new Promise(resolve=>{release=resolve})
  request.mockImplementation(async (_selection:HistorySelection,options:{after?:unknown})=>options.after?nextPage:
    {items:makeRows(1,32,100),has_more:true,next_cursor:{received_utc:from(100),collection_id:1,sequence:32}})
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[{...targets[0]!,before:from(1000)}]},global:{stubs:{ElButton:button,ElSlider:true,ElSelect:true,ElOption:true}}})
  try{
    await flushPromises()
    const click=(label:string)=>wrapper.findAll('button').find(b=>b.text()===label)!.trigger('click')
    const clock=()=>wrapper.get('[data-testid="native-replay-clock"]').text()
    expect(clock()).toContain('.000')
    await click('播放回放');await vi.advanceTimersByTimeAsync(100);await flushPromises()
    expect(request).toHaveBeenCalledWith(expect.objectContaining({addressId:'13'}),expect.objectContaining({after:{received_utc:from(100),collection_id:1,sequence:32}}))
    expect(clock()).toContain('.100')
    expect(clock()).toContain('游标等待')
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(clock()).toContain('.100')
    release({items:makeRows(33,1,500),has_more:false,next_cursor:null});await flushPromises()
    await vi.advanceTimersByTimeAsync(100);await flushPromises()
    expect(clock()).toContain('.200')
    await click('暂停回放')
    await vi.advanceTimersByTimeAsync(500);await flushPromises()
    expect(clock()).toContain('.200')
    expect(clock()).toContain('已暂停')
    const navigator=wrapper.findComponent({name:'HistoryV2TimeNavigator'})
    navigator.vm.$emit('update:playback-speed',2)
    await click('播放回放');await vi.advanceTimersByTimeAsync(100);await flushPromises()
    expect(clock()).toContain('.400')
    await click('暂停回放')
    navigator.vm.$emit('update:viewport',{start_time:from(300),end_time:from(900)});await flushPromises()
    expect(request).toHaveBeenLastCalledWith(expect.objectContaining({from:from(300),before:from(900),deviceId:'17',addressId:'13'}),expect.objectContaining({after:undefined}))
    await wrapper.get('input[aria-label="回放时间游标"]').setValue('200');await flushPromises()
    expect(request).toHaveBeenLastCalledWith(expect.objectContaining({from:from(500),before:from(900)}),expect.objectContaining({after:undefined}))
    await click('回到起点');await flushPromises()
    expect(request).toHaveBeenLastCalledWith(expect.objectContaining({from:from(300),before:from(900)}),expect.objectContaining({after:undefined}))
  }finally{wrapper.unmount();vi.useRealTimers()}
})

it('replays from the end with one click only after a successful first page',async()=>{
  vi.useFakeTimers({toFake:['setInterval','clearInterval','performance']})
  const start=Date.parse(binding.from)
  const target={...targets[0]!,before:new Date(start+200).toISOString()}
  const empty={items:[],has_more:false,next_cursor:null}
  request.mockReset().mockResolvedValue(empty)
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[target]},global:{stubs:{ElButton:button,ElSlider:true,ElSelect:true,ElOption:true}}})
  try{
    await flushPromises()
    const click=(label:string)=>wrapper.findAll('button').find(b=>b.text()===label)!.trigger('click')
    const clock=()=>wrapper.get('[data-testid="native-replay-clock"]').text()
    await click('播放回放');await vi.advanceTimersByTimeAsync(200)
    expect(clock()).toContain('到达范围终点')
    let finish!:(value:typeof empty)=>void
    request.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await click('播放回放')
    expect(request.mock.calls[1]?.[0]).toMatchObject({from:target.from,before:target.before})
    expect(clock()).toContain('游标等待')
    finish(empty);await flushPromises()
    expect(clock()).toContain('播放中')
    await vi.advanceTimersByTimeAsync(200)
    expect(clock()).toContain('到达范围终点')

    request.mockRejectedValueOnce(new Error('archive temporarily unavailable'))
    await click('播放回放');await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('读取失败')
    expect(clock()).not.toContain('播放中')
    await click('重试当前读取');await flushPromises()
    expect(clock()).toContain('已暂停')
    await click('播放回放');await vi.advanceTimersByTimeAsync(200)
    request.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await click('播放回放')
    const signal=request.mock.calls.at(-1)![1].signal as AbortSignal
    await wrapper.setProps({targets:[{...target,before:new Date(start+300).toISOString()}]})
    expect(signal.aborted).toBe(true)
    finish(empty);await flushPromises()
    expect(clock()).toContain('已暂停')
  }finally{wrapper.unmount();vi.useRealTimers()}
})

it('stops a playing cursor on failed continuation and retains the previously verified page',async()=>{
  vi.useFakeTimers({toFake:['setInterval','clearInterval','performance']})
  const start=Date.parse(binding.from),when=new Date(start+100).toISOString()
  const items=Array.from({length:32},(_,i)=>({run_id:1,session_id:null,sequence:i+1,task_id:null,capture_launch_id:null,
    source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP',received_at:when,received_utc:when}))
  request.mockImplementation(async (_selection,options)=>{if(options.after)throw Error('Raw proof unavailable');return {items,has_more:true,next_cursor:{received_utc:when,collection_id:1,sequence:32}}})
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[{...targets[0]!,before:new Date(start+5000).toISOString()}]},global:{stubs:{ElButton:button,ElSlider:true,ElSelect:true,ElOption:true}}})
  try{
    await flushPromises()
    await wrapper.findAll('button').find(b=>b.text()==='播放回放')!.trigger('click')
    await vi.advanceTimersByTimeAsync(100);await flushPromises()
    expect(wrapper.text()).toContain('未跳过任何地址')
    expect(wrapper.findAll('li')).toHaveLength(32)
    expect(wrapper.text()).toContain('第 1 页')
    await vi.advanceTimersByTimeAsync(1000);await flushPromises()
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('.100')
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('已暂停')
  }finally{wrapper.unmount();vi.useRealTimers()}
})

it('retains the verified chart on failed continuation and replaces it only after the next page is verified',async()=>{
  const stamp=binding.from,nextStamp=new Date(Date.parse(stamp)+1000).toISOString()
  const item={run_id:1,session_id:null,sequence:1,task_id:null,capture_launch_id:null,source_id:4,generation_id:5,
    device_id:17,address_id:13,role:'BACKUP',received_at:stamp,received_utc:stamp}
  const items=Array.from({length:32},(_,index)=>({...item,sequence:index+1}))
  const nextItem={...item,sequence:33,received_at:nextStamp,received_utc:nextStamp}
  const cursor={received_utc:stamp,collection_id:1,sequence:32}
  request.mockReset().mockResolvedValueOnce({items,has_more:true,next_cursor:cursor})
    .mockRejectedValueOnce(Error('next page unavailable'))
    .mockResolvedValueOnce({items:[nextItem],has_more:false,next_cursor:null})
  const verified=verifiedBackup(stamp)
  const nextVerified={...verified,received_at:nextStamp,rtt_display_ms:10,proof:{...verified.proof,receivedAt:nextStamp,rttMs:10}}
  let finish!: (value:typeof verified[])=>void
  chartProof.mockReset().mockResolvedValueOnce([verified])
    .mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[targets[0]!]},global:{stubs:{ElButton:button,QuickPingChart:true}}})
  try{
    await flushPromises()
    const click=async(label:string)=>{await wrapper.findAll('button').find(b=>b.text()===label)!.trigger('click');await flushPromises()}
    await click('核验本页探测并绘图')
    const graph=wrapper.findComponent({name:'QuickPingChart'})
    expect(graph.props('rows')).toEqual([verified])
    const quality = wrapper.get('[data-testid="ground-history-quality"]')
    expect(quality.get('[data-testid="quality-loss"]').text()).toBe('0 / 1')
    expect(quality.text()).toContain('时段丢包率不可用（缺少完整发送量）')
    expect(wrapper.get('[data-testid="quality-rtt"]').text()).toBe('1 · 0 / 0 / 0 / 0')
    const distribution = wrapper.get('[data-testid="quality-rtt-distribution"]')
    expect(distribution.get('dt').text()).toBe('[0, 10)')
    expect(distribution.get('dd').text()).toBe('1 / 1')
    expect(wrapper.find('[data-testid="quality-loss-events"]').exists()).toBe(false)
    await click('下一页')
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.text()).toContain('未跳过任何地址')
    expect(wrapper.findComponent({name:'QuickPingChart'}).vm).toBe(graph.vm)
    expect(graph.props('rows')).toEqual([verified])
    expect(chartProof).toHaveBeenCalledTimes(1)

    await click('重试当前读取')
    expect(request.mock.calls[1]![1].after).toEqual(cursor)
    expect(request.mock.calls[2]![1].after).toEqual(cursor)
    expect(wrapper.text()).toContain('第 2 页')
    expect(wrapper.findComponent({name:'QuickPingChart'}).exists()).toBe(false)
    expect(chartProof.mock.calls[1]![0]).toEqual([{target:targets[0],item:nextItem}])
    finish([nextVerified]);await flushPromises()
    expect(wrapper.findComponent({name:'QuickPingChart'}).props('rows')).toEqual([nextVerified])
    expect(wrapper.findComponent({name:'QuickPingChart'}).props('selectedTime')).toBe(nextStamp)
    expect(wrapper.get('[data-testid="quality-rtt"]').text()).toBe('1 · 10 / 10 / 10 / 10')
    await click('关闭本页探测图')
    chartProof.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    await click('核验本页探测并绘图')
    const signal=chartProof.mock.calls[2]![1] as AbortSignal
    await wrapper.setProps({targets:[]});await flushPromises()
    expect(signal.aborted).toBe(true)
    finish([nextVerified]);await flushPromises()
    expect(wrapper.findComponent({name:'QuickPingChart'}).exists()).toBe(false)
  }finally{wrapper.unmount()}
})

it('keeps the current verified chart and page when the next lane read is cancelled',async()=>{
  const stamp=binding.from,item={run_id:1,session_id:null,sequence:1,task_id:null,capture_launch_id:null,source_id:4,generation_id:5,
    device_id:17,address_id:13,role:'BACKUP',received_at:stamp,received_utc:stamp}
  const pageItems=Array.from({length:32},(_,index)=>({...item,sequence:index+1}))
  request.mockReset().mockResolvedValueOnce({items:pageItems,has_more:true,next_cursor:{received_utc:stamp,collection_id:1,sequence:32}})
  let finish!: (value:{items:typeof pageItems;has_more:boolean;next_cursor:null})=>void
  request.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
  const verified=verifiedBackup(stamp)
  chartProof.mockReset().mockResolvedValueOnce([verified])
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[targets[0]!]},global:{stubs:{ElButton:button,QuickPingChart:true}}})
  try{
    await flushPromises()
    const click=async(label:string)=>{await wrapper.findAll('button').find(b=>b.text()===label)!.trigger('click');await flushPromises()}
    await click('核验本页探测并绘图')
    await click('下一页')
    const oldChart=wrapper.findComponent({name:'QuickPingChart'})
    expect(oldChart.props('rows')).toEqual([verified])
    await wrapper.findAll('button').find(b=>b.text()==='下一页')!.trigger('click')
    await wrapper.findAll('button').find(b=>b.text()==='停止多地址查询')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已核验的记录和图表保持不变')
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.findComponent({name:'QuickPingChart'}).props('rows')).toEqual([verified])
    finish({items:[],has_more:false,next_cursor:null});await flushPromises()
    expect(wrapper.findAll('li')).toHaveLength(32)
    expect(wrapper.findComponent({name:'QuickPingChart'}).props('rows')).toEqual([verified])
  }finally{wrapper.unmount()}
})

it('does not let a late manual page callback move the cursor after a new viewport query',async()=>{
  const stamp=binding.from,nextStamp=new Date(Date.parse(stamp)+1000).toISOString()
  const item={run_id:1,session_id:null,sequence:1,task_id:null,capture_launch_id:null,source_id:4,generation_id:5,
    device_id:17,address_id:13,role:'BACKUP',received_at:stamp,received_utc:stamp}
  const first=Array.from({length:32},(_,index)=>({...item,sequence:index+1}))
  const second=Array.from({length:32},(_,index)=>({...item,sequence:index+33,received_at:nextStamp,received_utc:nextStamp}))
  const firstCursor={received_utc:stamp,collection_id:1,sequence:32},secondCursor={received_utc:nextStamp,collection_id:1,sequence:64}
  let finish!: (value:{items:typeof second;has_more:boolean;next_cursor:null})=>void
  request.mockReset().mockResolvedValueOnce({items:first,has_more:true,next_cursor:firstCursor})
    .mockResolvedValueOnce({items:second,has_more:true,next_cursor:secondCursor})
    .mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
  const viewportStart=new Date(Date.parse(stamp)+2000).toISOString()
  const viewportEnd=new Date(Date.parse(stamp)+4000).toISOString()
  const positioned={...item,sequence:70,received_at:viewportStart,received_utc:viewportStart}
  request.mockResolvedValueOnce({items:[positioned],has_more:false,next_cursor:null})
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[{...targets[0]!,before:new Date(Date.parse(stamp)+5000).toISOString()}]},global:{stubs:{ElButton:button}}})
  try{
    await flushPromises()
    const click=async(label:string)=>{await wrapper.findAll('button').find(b=>b.text()===label)!.trigger('click');await flushPromises()}
    await click('下一页')
    expect(wrapper.text()).toContain('第 2 页')
    await wrapper.findAll('button').find(b=>b.text()==='下一页')!.trigger('click')
    await wrapper.findComponent({name:'HistoryV2TimeNavigator'}).vm.$emit('update:viewport',{start_time:viewportStart,end_time:viewportEnd})
    await flushPromises()
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('游标 2026-12-21 08:00:02.000')
    finish({items:[],has_more:false,next_cursor:null});await flushPromises()
    expect(wrapper.text()).toContain('第 1 页')
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('游标 2026-12-21 08:00:02.000')
  }finally{wrapper.unmount()}
})

function verifiedBackup(stamp: string) {
  return {target_ip:'实际备用地址',received_at:stamp,status:'SUCCESS',rtt_display_ms:0,loss_percent:0,
    proof:{target:targets[0]!,source:'4',generation:'5',collection:'1',sequence:1n,observedAddress:'10.0.0.3',
      returned:false,receivedAt:stamp,outcome:'REPLY' as const,rttMs:0}}
}

it('shows an empty quality result only after the selected receive window finishes reading', async () => {
  const empty = {items:[],has_more:false,next_cursor:null}
  request.mockReset().mockResolvedValueOnce(empty)
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[targets[0]!]},
    global:{stubs:{ElButton:button,QuickPingChart:true}}})
  try {
    await flushPromises()
    const click=async(label:string)=>{await wrapper.findAll('button').find(b=>b.text()===label)!.trigger('click');await flushPromises()}
    const noResult='本页没有已核证的探测结果。'
    await click('核验本页探测并绘图')
    expect(wrapper.text()).toContain(noResult)
    expect(wrapper.get('[data-testid="quality-loss"]').text()).toBe('无本页样本')

    let finish!:(result:typeof empty)=>void
    request.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}))
    const from=new Date(Date.parse(binding.from)+1000).toISOString()
    wrapper.getComponent({name:'HistoryV2TimeNavigator'}).vm.$emit('update:viewport',{start_time:from,end_time:binding.before})
    await flushPromises()
    expect(request).toHaveBeenLastCalledWith(expect.objectContaining({from,before:binding.before}),expect.anything())
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('读取所选来源')
    expect(wrapper.text()).not.toContain(noResult)
    expect(wrapper.find('[data-testid="ground-history-quality"]').exists()).toBe(false)

    await click('停止多地址查询')
    finish(empty);await flushPromises()
    expect(wrapper.text()).toContain('查询已停止')
    expect(wrapper.text()).not.toContain(noResult)

    request.mockRejectedValueOnce(Error('scope unavailable'))
    await click('从起始时间重新查询')
    expect(wrapper.get('[role="alert"]').text()).toContain('读取失败')
    expect(wrapper.text()).not.toContain(noResult)

    request.mockResolvedValueOnce(empty)
    await click('重试当前读取')
    expect(wrapper.text()).toContain(noResult)
    expect(wrapper.get('[data-testid="quality-loss"]').text()).toBe('无本页样本')
  } finally { wrapper.unmount() }
})

it('shows independent quality rows for local and returned probes at the same catalog address',async()=>{
  const stamp=binding.from, local=verifiedBackup(stamp)
  const item={run_id:1,session_id:null,sequence:1,task_id:null,capture_launch_id:null,source_id:4,generation_id:5,
    device_id:17,address_id:13,role:'BACKUP',received_at:stamp,received_utc:stamp}
  request.mockReset().mockResolvedValue({items:[item,{...item,run_id:2}],has_more:false,next_cursor:null})
  chartProof.mockReset().mockResolvedValue([{...local,status:'PACKET_LOSS',rtt_display_ms:null,loss_percent:100,
    proof:{...local.proof,collection:'2',returned:true,outcome:'NO_REPLY',rttMs:null}},local])
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[targets[0]!]},
    global:{stubs:{ElButton:button,QuickPingChart:true}}})
  try{
    await flushPromises()
    await wrapper.findAll('button').find(b=>b.text()==='核验本页探测并绘图')!.trigger('click');await flushPromises()
    const rows=wrapper.get('[data-testid="ground-history-quality"]').findAll('tbody')
    expect(rows.map(row=>row.get('[data-testid="quality-loss"]').text())).toEqual(['0 / 1','1 / 1'])
    expect(rows[0]!.text()).toContain('BACKUP · 本机')
    expect(rows[1]!.text()).toContain('BACKUP · 其他电脑回传')
    expect(rows[0]!.findAll('tr')[0]!.findAll('td').slice(-2).map(cell=>cell.text())).toEqual(['不可判定','不可判定'])
    expect(rows[1]!.findAll('tr')[0]!.findAll('td').slice(-2).map(cell=>cell.text())).toEqual(['不可判定','不可判定'])
    expect(rows[0]!.find('[data-testid="quality-loss-events"]').exists()).toBe(false)
    expect(rows[1]!.get('[data-testid="quality-loss-events"]').text()).toContain('4/5/2/1')
  }finally{wrapper.unmount()}
})


it('locates the exact verified Heartbeat loss from the quality list in the replay cursor',async()=>{
  const first='2026-12-21T00:00:00.123Z',second='2026-12-21T00:00:00.456Z'
  const metadata=(sequence:number,received_utc:string)=>({run_id:1,session_id:null,sequence,task_id:null,capture_launch_id:null,
    source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP',received_at:received_utc,received_utc})
  const noReply=(target:typeof targets[number],sequence:bigint,receivedAt:string)=>({target_ip:'实际备用地址',received_at:receivedAt,status:'PACKET_LOSS',rtt_display_ms:null,loss_percent:100,
    proof:{target,source:'4',generation:'5',collection:'1',sequence,observedAddress:'10.0.0.3',returned:false,
      receivedAt,outcome:'NO_REPLY' as const,rttMs:null}})
  request.mockReset().mockResolvedValue({items:[metadata(1,first),metadata(2,second)],has_more:false,next_cursor:null})
  chartProof.mockReset().mockImplementation(async(probes:{target:typeof targets[number];item:{sequence:number;received_utc:string}}[])=>
    probes.map(({target,item})=>noReply(target,BigInt(item.sequence),item.received_utc)))
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[targets[0]!]},global:{stubs:{ElButton:button,QuickPingChart:true}}})
  try{
    await flushPromises()
    await wrapper.findAll('button').find(item=>item.text()==='核验本页探测并绘图')!.trigger('click');await flushPromises()
    const quality=wrapper.get('[data-testid="ground-history-quality"]')
    await quality.get('summary').trigger('click')
    expect(quality.findAll('button').filter(item=>item.text()==='定位时间')).toHaveLength(2)
    await quality.findAll('button').filter(item=>item.text()==='定位时间')[1]!.trigger('click')
    expect(wrapper.get('ol li.focused').text()).toContain('08:00:00.456')
    expect(wrapper.findComponent({name:'HistoryV2TimeNavigator'}).props('selectedTime')).toBe(second)
    expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('已暂停')
    const clearCount = wrapper.emitted('clearDetail')!.length
    await quality.findAll('button').find(item => item.text() === '段前 Syslog')!.trigger('click')
    expect(wrapper.emitted('clearDetail')).toHaveLength(clearCount + 1)
    expect(wrapper.emitted('lossContext')?.[0]).toEqual([
      expect.objectContaining({ target: expect.objectContaining({ addressId: '13' }), receivedAt: first }), 'before',
    ])
    expect(wrapper.findComponent({name:'HistoryV2TimeNavigator'}).props('selectedTime')).toBe(first)
  }finally{wrapper.unmount()}
})

it('does not advance the index page while active probe verification is pending, failed, or stopped',async()=>{
  const firstRows=Array.from({length:32},(_,i)=>({run_id:1,session_id:null,sequence:i+1,task_id:null,capture_launch_id:null,
    source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP',received_at:binding.from,received_utc:binding.from}))
  request.mockReset().mockImplementation(async(selection:HistorySelection,options:{after?:unknown})=>{
    if(selection.addressId==='14')return {items:[],has_more:false,next_cursor:null}
    return options.after?{items:[{...firstRows[0]!,sequence:33}],has_more:false,next_cursor:null}:
      {items:firstRows,has_more:true,next_cursor:{received_utc:binding.from,collection_id:1,sequence:32}}
  })
  let rejectVerification!:(error:Error)=>void
  chartProof.mockReset()
    .mockImplementationOnce(()=>new Promise((_resolve,reject)=>{rejectVerification=reject}))
    .mockImplementationOnce(()=>new Promise(()=>{}))
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets},global:{stubs:{ElButton:button,QuickPingChart:true}}})
  const control=(label:string)=>wrapper.findAll('button').find(b=>b.text()===label)!
  try{
    await flushPromises()
    const initialRequests=request.mock.calls.length
    await control('核验本页探测并绘图').trigger('click');await flushPromises()
    expect(control('下一页').attributes('disabled')).toBeDefined()
    rejectVerification(Error('Raw unavailable'));await flushPromises()
    expect(wrapper.text()).toContain('未绘制部分结果')
    expect(control('下一页').attributes('disabled')).toBeDefined()
    await control('下一页').trigger('click');await flushPromises()
    expect(request).toHaveBeenCalledTimes(initialRequests)
    await control('重新核验本页').trigger('click');await flushPromises()
    await control('停止核验探测').trigger('click');await flushPromises()
    expect(control('下一页').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('第 1 页')
    await control('关闭本页探测图').trigger('click');await flushPromises()
    expect(control('下一页').attributes('disabled')).toBeUndefined()
    await control('下一页').trigger('click');await flushPromises()
    expect(request).toHaveBeenCalledTimes(initialRequests+1)
    expect(wrapper.text()).toContain('第 2 页')
  }finally{wrapper.unmount()}
})

it('opens actual mature scatter only after all current-page probe evidence and clears it on failed new scope',async()=>{
  const stamp=binding.from
  const item={run_id:1,session_id:null,sequence:1,task_id:null,capture_launch_id:null,source_id:4,generation_id:5,device_id:17,address_id:13,role:'BACKUP',received_at:stamp,received_utc:stamp}
  request.mockReset().mockResolvedValue({items:[item],has_more:false,next_cursor:null})
  const verified=verifiedBackup(stamp)
  chartProof.mockReset().mockResolvedValueOnce([verified]).mockRejectedValueOnce(Error('Raw unavailable')).mockResolvedValueOnce([verified])
  const wrapper=mount(GroundNativeMultiAddressHistory,{props:{targets:[targets[0]!]},global:{stubs:{ElButton:button,ElSlider:true,ElSelect:true,ElOption:true,QuickPingChart:true}}})
  await flushPromises()
  expect(wrapper.findComponent({name:'QuickPingChart'}).exists()).toBe(false)
  await wrapper.findAll('button').find(b=>b.text()==='核验本页探测并绘图')!.trigger('click');await flushPromises()
  expect(chartProof).toHaveBeenCalledWith([{target:targets[0],item}],expect.anything())
  const graph=wrapper.findComponent({name:'QuickPingChart'})
  expect(graph.exists()).toBe(true)
  expect(graph.props('rows')).toEqual([verified])
  expect(graph.props('discreteSamples')).toBe(true)
  expect(graph.props('selectedTime')).toBe(stamp)
  await wrapper.findAll('button').find(b=>b.text()==='从起始时间重新查询')!.trigger('click');await flushPromises()
  expect(wrapper.findComponent({name:'QuickPingChart'}).exists()).toBe(false)
  expect(wrapper.text()).toContain('未绘制部分结果')
  expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('1 / 1 条观测')
  await wrapper.findAll('button').find(b=>b.text()==='重新核验本页')!.trigger('click');await flushPromises()
  expect(chartProof).toHaveBeenCalledTimes(3)
  expect(wrapper.findComponent({name:'QuickPingChart'}).exists()).toBe(true)
  expect(wrapper.text()).not.toContain('未绘制部分结果')
  await wrapper.findAll('button').find(b=>b.text()==='关闭本页探测图')!.trigger('click');await flushPromises()
  expect(wrapper.findComponent({name:'QuickPingChart'}).exists()).toBe(false)
  expect(wrapper.findAll('li')).toHaveLength(1)
  expect(wrapper.get('[data-testid="native-replay-clock"]').text()).toContain('1 / 1 条观测')
  wrapper.unmount()
})
