import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'
import { createHash } from 'node:crypto'
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { resolve } from 'node:path'
import { gzipSync } from 'node:zlib'

import { afterEach, describe, expect, it, vi } from 'vitest'

import { validatePersistentArtifactRequest } from '../src/main/persistent-artifact-download'
import { BackendDownloadManager } from '../src/main/backend-download'
import { GrantedPathRegistry } from '../src/main/path-access'
import { DESKTOP_SESSION_HEADER } from '../src/shared/bridge'

const cleanup: Array<() => Promise<void>> = []

afterEach(async () => {
  vi.restoreAllMocks()
  await Promise.all(cleanup.splice(0).map((callback) => callback()))
})

describe('backend download manager', () => {
  it.each([
    { format: 'json', mime: 'application/json', raw: false },
    { format: 'zip', mime: 'application/zip', raw: false },
    { format: 'log', mime: 'application/octet-stream', raw: true },
    { format: 'gz', mime: 'application/gzip', raw: true },
  ])('saves an exact local MESH $format file through the persistent product action', async ({ format, mime, raw }) => {
    const scope = { siteId: '19', launchId: 'a'.repeat(32) }
    const text = Buffer.from('synthetic MESH evidence')
    const payload = format === 'gz' ? gzipSync(text) : text
    const digest = createHash('sha256').update(payload).digest('hex')
    const request = {
      apiPath: '/api/v2/integer/local-mesh-log/inspect/' + (raw ? 'history/9007199254740999/raw' : 'reports/' + 'b'.repeat(32)),
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId,
        ...(raw ? { session_id: '2', origin_launch_id: 'b'.repeat(32), raw_sha256: digest } : {}) },
      suggestedName: 'mesh-evidence.' + format,
      expectedSizeBytes: payload.length, expectedSha256: digest,
    }
    const scopedRequest = validatePersistentArtifactRequest(request, scope)
    for (const query of [{ ...request.query, site_id: '20' }, { ...request.query, requested_launch_id: 'c'.repeat(32) },
      { ...request.query, extra: 'value' }]) {
      expect(() => validatePersistentArtifactRequest({ ...request, query }, scope)).toThrow()
    }
    expect(() => validatePersistentArtifactRequest({ ...request, destinationPath: `C:/unauthorized.${format}` }, scope)).toThrow()
    if (raw) {
      for (const invalid of [
        { expectedSha256: '0'.repeat(64) },
        { query: { ...request.query, session_id: '02' } },
        { query: { ...request.query, origin_launch_id: 'unverified' } },
        { apiPath: request.apiPath.replace('9007199254740999', '9223372036854775808') },
      ]) expect(() => validatePersistentArtifactRequest({ ...request, ...invalid }, scope)).toThrow()
    }
    const directory = await tempDirectory()
    let target = resolve(directory, request.suggestedName)
    let wrongFormat = false
    let wrongBytes = false
    let accept = false
    let calls = 0
    const server = await loopbackServer((req, res) => {
      calls++
      expect(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()]).toBe('f'.repeat(48))
      const url = new URL(req.url ?? '', server.origin)
      expect(url.pathname).toBe(request.apiPath)
      expect(Object.fromEntries(url.searchParams)).toEqual(request.query)
      res.writeHead(200, { 'Cache-Control': 'no-store', 'Content-Length': payload.length,
        'Content-Type': wrongFormat ? 'application/pdf' : mime,
        'X-Content-SHA256': digest })
      res.end(wrongBytes ? Buffer.alloc(payload.length) : payload)
    })
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'f'.repeat(48) }) },
      dialog: { showSaveDialog: async () => accept ? { canceled: false, filePath: target } : { canceled: true } },
      window: {}, pathRegistry: new GrantedPathRegistry(), exclusivePublication: true,
    })
    expect((await manager.download(scopedRequest)).status).toBe('cancelled')
    expect(calls).toBe(0)
    accept = true
    expect((await manager.download(scopedRequest)).status).toBe('saved')
    expect(await readFile(target)).toEqual(payload)
    target = resolve(directory, 'mismatch.' + format)
    wrongFormat = true
    expect((await manager.download(scopedRequest)).status).toBe('failed')
    wrongFormat = false
    wrongBytes = true
    expect((await manager.download(scopedRequest)).status).toBe('failed')
    expect(await readdir(directory)).toEqual([request.suggestedName])
    await manager.shutdown()
  })

  it('accepts native task operation-based filenames but rejects display labels containing slash or IPv6 colon',()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:'/api/v2/integer/tasks/history/71/raw',query:{site_id:'8',requested_launch_id:scope.launchId,
      session_id:'72',receipt_sha256:'b'.repeat(64)}}
    expect(()=>validatePersistentArtifactRequest({...request,suggestedName:'NetConsole-V2-AC/FIT-AP 资源-71.raw'},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,suggestedName:'NetConsole-V2-交换机端口 · 2001:db8::1-71.raw'},scope)).toThrow()
    expect(validatePersistentArtifactRequest({...request,suggestedName:'NetConsole-V2-AC_FIT_AP_RESOURCES-71.raw'},scope).suggestedName).toBe('NetConsole-V2-AC_FIT_AP_RESOURCES-71.raw')
    expect(validatePersistentArtifactRequest({...request,suggestedName:'NetConsole-V2-SWITCH_PORT_INVENTORY-71.raw'},scope).suggestedName).toBe('NetConsole-V2-SWITCH_PORT_INVENTORY-71.raw')
  })
  it('saves only exact persisted task raw with current session and matching receipt without overwrite',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:'/api/v2/integer/tasks/history/71/raw',query:{site_id:'8',requested_launch_id:scope.launchId,
       session_id:'72',receipt_sha256:'b'.repeat(64)},suggestedName:'history.raw'}
    for(const change of [{site_id:'9'},{session_id:'0'},{session_id:'9223372036854775808'},{receipt_sha256:'wrong'},{extra:'yes'}])
      expect(()=>validatePersistentArtifactRequest({...request,query:{...request.query,...change}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,query:{site_id:'8',requested_launch_id:scope.launchId}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,destinationPath:'C:/unsafe.raw'},scope)).toThrow()
    const directory=await tempDirectory(),bytes=Buffer.from([0,1,255,3])
    let target=resolve(directory,'history.raw'),bad=false
    let observed=''
    const server=await loopbackServer(async(req,res)=>{
      observed=req.url??''
      res.writeHead(200,{'Cache-Control':'no-store','Content-Length':bytes.length,'Content-Type':'application/octet-stream',
        'x-netconsole-raw-receipt-sha256':bad?'d'.repeat(64):request.query.receipt_sha256,
        'x-netconsole-raw-payload-sha256':createHash('sha256').update(bytes).digest('hex')})
      res.end(bytes)
    })
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog:{showSaveDialog:async()=>({canceled:false,filePath:target})},window:{},pathRegistry:new GrantedPathRegistry()})
    const download=()=>manager.download(validatePersistentArtifactRequest(request,scope))
    expect((await download()).status).toBe('saved')
    expect(Object.fromEntries(new URL(observed,server.origin).searchParams)).toEqual(request.query)
    expect(await readFile(target)).toEqual(bytes)
    expect((await download()).status).toBe('failed')
    bad=true;target=resolve(directory,'wrong.raw')
    expect((await download()).status).toBe('failed')
    expect(await readdir(directory)).toEqual(['history.raw'])
    await manager.shutdown()
  })
  it.each(['switch-lldp-neighbors', 'switch-port-facts'])('saves exact %s JSON after checking the receipt and response bytes', async (endpoint) => {
    const scope = { siteId: '8', launchId: 'a'.repeat(32) }
    const request = {
      apiPath: '/api/v2/integer/tasks/history/9007199254740993/' + endpoint,
      query: { site_id: '8', requested_launch_id: scope.launchId, session_id: '9007199254740994', receipt_sha256: 'b'.repeat(64) },
      suggestedName: 'history.json',
    }
    const artifact = validatePersistentArtifactRequest(request, scope)
    for (const query of [
      { ...request.query, requested_launch_id: 'c'.repeat(32) },
      { ...request.query, receipt_sha256: '' },
      { ...request.query, session_id: '9223372036854775808' },
      { ...request.query, address_id: '20' },
    ]) expect(() => validatePersistentArtifactRequest({ ...request, query }, scope)).toThrow()
    expect(() => validatePersistentArtifactRequest({ ...request, destinationPath: 'C:/bypass.json' }, scope)).toThrow()
    expect(() => validatePersistentArtifactRequest({ ...request, suggestedName: 'history.raw' }, scope)).toThrow()
    expect(() => validatePersistentArtifactRequest({ ...request, apiPath: request.apiPath.replace('9007199254740993', '9223372036854775808') }, scope)).toThrow()

    const directory = await tempDirectory()
    let target = resolve(directory, request.suggestedName)
    let accept = false
    let responseError: 'receipt' | 'digest' | 'format' | undefined
    let requests = 0
    const payload = Buffer.from(JSON.stringify({ task_id: '9007199254740993', session_id: request.query.session_id,
      receipt_sha256: request.query.receipt_sha256, captured_address: '192.0.2.82', role: 'BACKUP', items: [] }))
    const digest = createHash('sha256').update(payload).digest('hex')
    const server = await loopbackServer((req, res) => {
      requests++
      expect(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()]).toBe('f'.repeat(48))
      const url = new URL(req.url ?? '', server.origin)
      expect(url.pathname).toBe(request.apiPath)
      expect(Object.fromEntries(url.searchParams)).toEqual(request.query)
      res.writeHead(200, { 'Cache-Control': 'no-store', 'Content-Length': payload.length,
        'Content-Type': responseError === 'format' ? 'text/plain' : 'application/json',
        'X-Content-SHA256': responseError === 'digest' ? 'f'.repeat(64) : digest,
        'X-NetConsole-Raw-Receipt-SHA256': responseError === 'receipt' ? 'e'.repeat(64) : request.query.receipt_sha256 })
      res.end(payload)
    })
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'f'.repeat(48) }) },
      dialog: { showSaveDialog: async () => accept ? { canceled: false, filePath: target } : { canceled: true } },
      window: {}, pathRegistry: new GrantedPathRegistry(),
    })
    expect(await manager.download(artifact)).toEqual({ status: 'cancelled' })
    expect(requests).toBe(0)
    accept = true
    expect(await manager.download(artifact)).toMatchObject({ status: 'saved' })
    expect(await readFile(target)).toEqual(payload)
    expect(await manager.download(artifact)).toMatchObject({ status: 'failed', errorCode: 'SAVE_TARGET_CHANGED' })
    target = resolve(directory, 'invalid.json')
    for (responseError of ['receipt', 'digest', 'format'] as const) {
      expect(await manager.download(artifact)).toMatchObject({ status: 'failed', errorCode: 'FILE_INTEGRITY_MISMATCH' })
    }
    expect(await readdir(directory)).toEqual([request.suggestedName])
    await manager.shutdown()
  })
  it('validates and exclusively saves one approved Quick Ping probe Raw through Main Save As',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:'/api/v2/integer/quick-ping/history/71/raw',query:{site_id:'8',launch_id:scope.launchId,
      session_id:'72',probe_sequence:'1',receipt_sha256:'b'.repeat(64)},suggestedName:'NetConsole-V2-Quick-Ping-71-probe-2.raw'}
    expect(validatePersistentArtifactRequest(request,scope)).toEqual(request)
    for(const change of [{site_id:'9'},{launch_id:'c'.repeat(32)},{session_id:'0'},{probe_sequence:'3'},
      {receipt_sha256:'wrong'},{unexpected:'yes'},{prior_launch_id:scope.launchId}])
      expect(()=>validatePersistentArtifactRequest({...request,query:{...request.query,...change}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,destinationPath:'C:/unsafe.raw'},scope)).toThrow()
    const directory=await tempDirectory(),bytes=Buffer.from([0,1,255,3]),target=resolve(directory,request.suggestedName)
    const server=await loopbackServer(async(req,res)=>{
      expect(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()]).toBe('f'.repeat(48))
      expect(Object.fromEntries(new URL(req.url??'',server.origin).searchParams)).toEqual(request.query)
      res.writeHead(200,{'Cache-Control':'no-store','Content-Length':bytes.length,'Content-Type':'application/octet-stream',
        'x-netconsole-raw-receipt-sha256':request.query.receipt_sha256,
        'x-netconsole-raw-payload-sha256':createHash('sha256').update(bytes).digest('hex')})
      res.end(bytes)
    })
    const showSaveDialog=vi.fn(async()=>({canceled:false,filePath:target}))
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog:{showSaveDialog},window:{},pathRegistry:new GrantedPathRegistry()})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('saved')
    expect(showSaveDialog).toHaveBeenCalledOnce()
    expect(await readFile(target)).toEqual(bytes)
    await manager.shutdown()
  })
  it('integrity-checks one approved Syslog History Raw segment and keeps cancellation side-effect free', async () => {
    const scope = { siteId: '19', launchId: 'a'.repeat(32) }
    const payload = Buffer.from('sealed syslog raw segment\r\n')
    const payloadSha = createHash('sha256').update(payload).digest('hex')
    const request = {
      apiPath: '/api/v2/integer/syslog/history/raw',
      suggestedName: 'NetConsole-V2-Syslog-8-segment-2.raw',
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId, capture_launch_id: 'b'.repeat(32),
        run_id: '8', session_id: '9', raw_stream_id: '10', segment_id: '2', raw_sha256: payloadSha },
    }
    for (const change of [{ run_id: '0' }, { segment_id: '02' }, { capture_launch_id: 'invalid' },
      { raw_sha256: 'invalid' }, { unexpected: 'yes' }]) {
      expect(() => validatePersistentArtifactRequest({ ...request, query: { ...request.query, ...change } }, scope)).toThrow()
    }
    const directory = await tempDirectory()
    let cancelled = false
    let wrongDigest = false
    const fetchImpl = vi.fn<typeof fetch>((input, init) => fetch(input, init))
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200, { 'Cache-Control': 'no-store', 'Content-Length': payload.length,
        'Content-Type': 'application/octet-stream',
        'x-netconsole-raw-payload-sha256': wrongDigest ? '0'.repeat(64) : payloadSha })
      response.end(payload)
    })
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'f'.repeat(48) }) },
      dialog: { showSaveDialog: async () => cancelled ? { canceled: true, filePath: '' }
        : { canceled: false, filePath: resolve(directory, request.suggestedName) } },
      window: {}, pathRegistry: new GrantedPathRegistry(), exclusivePublication: true, fetchImpl,
    })
    const selected = validatePersistentArtifactRequest(request, scope)
    expect((await manager.download(selected)).status).toBe('saved')
    expect(await readFile(resolve(directory, request.suggestedName))).toEqual(payload)
    wrongDigest = true
    expect((await manager.download(selected)).status).toBe('failed')
    expect(await readdir(directory)).toEqual([request.suggestedName])
    cancelled = true
    const callsBeforeCancel = fetchImpl.mock.calls.length
    expect((await manager.download(selected)).status).toBe('cancelled')
    expect(fetchImpl).toHaveBeenCalledTimes(callsBeforeCancel)
    expect(await readdir(directory)).toEqual([request.suggestedName])
    await manager.shutdown()
  })

  it.each(['mapped', 'unassociated'])('saves exact %s Syslog fact Raw bytes through the fixed Save As contract', async selection => {
    const scope = { siteId: '19', launchId: 'a'.repeat(32) }
    const payload = Buffer.from([0, 0x80, 0xff, 0x0d])
    const payloadSha = createHash('sha256').update(payload).digest('hex')
    const selectionQuery: Record<string, string> = selection === 'mapped'
      ? { device_id: '17', address_id: '13', transport: 'TCP', keyword: 'literal' }
      : { source_ip: '192.0.2.5', mapping_state: 'UNMAPPED' }
    const request = {
      apiPath: '/api/v2/integer/history-index/syslog-facts',
      suggestedName: 'NetConsole-V2-Syslog-8-9-10-11.raw',
      expectedSizeBytes: payload.length, expectedSha256: payloadSha,
      query: { site_id: scope.siteId, requested_launch_id: scope.launchId, ...selectionQuery,
        received_from_ns: '1', received_before_ns: '100', limit: '1', after_received_ns: '2',
        after_session_id: '9', after_raw_stream_id: '10', after_sequence: '2',
        raw_run_id: '8', raw_segment_id: '2', raw_session_id: '9', raw_stream_id: '10', raw_sequence: '11',
        raw_received_ns: '50', raw_origin: 'MACHINE_RETURN', raw_sha256: payloadSha, segment_receipt_sha256: 'c'.repeat(64) },
    }
    for (const change of [
      { device_id: '18.0' }, { site_id: '20' }, { raw_session_id: '9223372036854775808' }, { raw_sequence: '011' },
      { raw_origin: 'LEGACY_WMESH_CONVERSION' }, { raw_sha256: 'd'.repeat(64) }, { segment_receipt_sha256: 'invalid' },
      { after_sequence: '0' }, { extra: 'yes' },
      ...(selection === 'unassociated'
        ? [{ address_id: '13' }, { transport: 'TCP' }, { mapping_state: 'MAPPED' }, { source_ip: 'fe80::1%7' }]
        : [{ source_ip: '192.0.2.5', mapping_state: 'UNMAPPED' }]),
    ]) {
      expect(() => validatePersistentArtifactRequest({ ...request, query: { ...request.query, ...change } }, scope)).toThrow()
    }
    expect(() => validatePersistentArtifactRequest({ ...request, expectedSizeBytes: 65536 }, scope)).toThrow()
    expect(() => validatePersistentArtifactRequest({ ...request, expectedSha256: 'd'.repeat(64) }, scope)).toThrow()
    expect(() => validatePersistentArtifactRequest({ ...request, destinationPath: 'C:/unsafe.raw' }, scope)).toThrow()

    const directory = await tempDirectory()
    let wrongReceipt = false
    let target = resolve(directory, request.suggestedName)
    let observedQuery = ''
    const server = await loopbackServer((incoming, response) => {
      observedQuery = incoming.url ?? ''
      response.writeHead(200, { 'Cache-Control': 'no-store', 'Content-Length': payload.length,
        'Content-Type': 'application/octet-stream',
        'x-netconsole-raw-payload-sha256': payloadSha,
        'x-netconsole-raw-receipt-sha256': wrongReceipt ? 'd'.repeat(64) : request.query.segment_receipt_sha256 })
      response.end(payload)
    })
    const showSaveDialog = vi.fn(async () => ({ canceled: false, filePath: target }))
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'f'.repeat(48) }) },
      dialog: { showSaveDialog }, window: {}, pathRegistry: new GrantedPathRegistry(),
    })
    expect((await manager.download(validatePersistentArtifactRequest(request, scope))).status).toBe('saved')
    expect(Object.fromEntries(new URL(observedQuery, server.origin).searchParams)).toEqual(request.query)
    expect(showSaveDialog).toHaveBeenCalledOnce()
    expect(await readFile(target)).toEqual(payload)
    target = resolve(directory, 'bad-size.raw')
    expect((await manager.download(validatePersistentArtifactRequest({ ...request, expectedSizeBytes: 5 }, scope))).status).toBe('failed')
    wrongReceipt = true
    target = resolve(directory, 'bad-receipt.raw')
    expect((await manager.download(validatePersistentArtifactRequest(request, scope))).status).toBe('failed')
    expect(await readdir(directory)).toEqual([request.suggestedName])
    await manager.shutdown()
  })
  it('saves only explicitly selected current wireless observation without overwrite, validates scope, MIME and actual hash',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:'/api/v2/integer/local-diagnostic/wireless-export',query:{site_id:scope.siteId,
      requested_launch_id:scope.launchId,scan_ref:'b'.repeat(32),rows:'1,2',format:'csv'},suggestedName:'wireless.csv'}
    for(const change of [{site_id:'9'},{scan_ref:'invalid'},{rows:'0,0'},{rows:'256'},{format:'xlsx'},{unexpected:'yes'}]){
      expect(()=>validatePersistentArtifactRequest({...request,query:{...request.query,...change}},scope)).toThrow()
    }
    expect(()=>validatePersistentArtifactRequest({...request,destinationPath:'C:/unsafe.csv'},scope)).toThrow()
    const directory=await tempDirectory(), bytes=Buffer.from('selected rows only')
    let selected=resolve(directory,'wireless.csv')
    let mode:'valid'|'hash'|'mime'='valid'
    let received=''
    const server=await loopbackServer(async(req,res)=>{
      received=req.url??''
      expect(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()]).toBe('f'.repeat(48))
      res.writeHead(200,{'Cache-Control':'no-store','Content-Length':bytes.length,
        'Content-Type':mode==='mime'?'application/json':req.url?.includes('format=xlsx')?'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':'text/csv',
        'x-netconsole-wireless-sha256':mode==='hash'?'0'.repeat(64):createHash('sha256').update(bytes).digest('hex')})
      res.end(bytes)
    })
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog:{showSaveDialog:async()=>({canceled:false,filePath:selected})},window:{},pathRegistry:new GrantedPathRegistry(),exclusivePublication:true})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('saved')
    expect(received).toContain('rows=1%2C2')
    expect(await readFile(selected)).toEqual(bytes)
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('failed')
    expect(await readFile(selected)).toEqual(bytes)
    selected=resolve(directory,'wrong-hash.csv');mode='hash'
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('failed')
    selected=resolve(directory,'wrong-mime.csv');mode='mime'
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('failed')
    expect(await readdir(directory)).toEqual(['wireless.csv'])
    mode='valid';selected=resolve(directory,'wireless.xlsx')
    const workbook={...request,suggestedName:'wireless.xlsx',query:{...request.query,format:'xlsx'}}
    expect((await manager.download(validatePersistentArtifactRequest(workbook,scope))).status).toBe('saved')
    expect(await readFile(selected)).toEqual(bytes)
  })
  it.each(['mr-mesh', 'ac-mesh', 'mr-mesh-switch-history', 'mr-channel-busy'])('saves exact %s Raw beyond preview length with selected receipt and exclusive publication',async(operation)=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:`/api/v2/integer/history-index/${operation}/71/result/raw`,query:{site_id:'8',requested_launch_id:scope.launchId,
      device_id:'11',address_id:'21',role:'BACKUP',session_id:'72',receipt_sha256:'b'.repeat(64)},suggestedName:'full-mr.raw'}
    for(const change of [{site_id:'9'},{requested_launch_id:'c'.repeat(32)},{address_id:'0'},{session_id:'9223372036854775808'},
      {role:'UNKNOWN'},{receipt_sha256:'wrong'},{unexpected:'yes'}])
      expect(()=>validatePersistentArtifactRequest({...request,query:{...request.query,...change}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,apiPath:request.apiPath.replace('/71/','/9223372036854775808/')},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,apiPath:request.apiPath.replace(operation,'mr-channel-busy-extra')},scope)).toThrow()
    for(const suggestedName of ['preview.txt','../escape.raw'])
      expect(()=>validatePersistentArtifactRequest({...request,suggestedName},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,destinationPath:'C:/unsafe.raw'},scope)).toThrow()
    const bytes=Buffer.alloc(97*1024+17)
    for(let i=0;i<bytes.length;i++)bytes[i]=i%256
    const hash=createHash('sha256').update(bytes).digest('hex')
    const directory=await tempDirectory()
    let target=resolve(directory,'full-mr.raw')
    let mode:'valid'|'receipt'|'hash'|'mime'|'cache'|'length'|'raced'='valid'
    let received=''
    const server=await loopbackServer(async(req,res)=>{
      received=req.url??''
      expect(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()]).toBe('f'.repeat(48))
      if(mode==='raced')await writeFile(target,'existing user file')
      res.writeHead(200,{'Cache-Control':mode==='cache'?'public':'no-store','Content-Length':mode==='length'?4*1024*1024+1:bytes.length,
        'Content-Type':mode==='mime'?'text/plain':'application/octet-stream',
        'x-netconsole-raw-receipt-sha256':mode==='receipt'?'d'.repeat(64):request.query.receipt_sha256,
        'x-netconsole-raw-payload-sha256':mode==='hash'?'0'.repeat(64):hash})
      res.end(bytes)
    })
    const dialog={showSaveDialog:vi.fn(async()=>({canceled:false,filePath:target}))}
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog,window:{},pathRegistry:new GrantedPathRegistry()})
    const download=()=>manager.download(validatePersistentArtifactRequest(request,scope))
    dialog.showSaveDialog.mockResolvedValueOnce({canceled:true,filePath:target})
    expect((await download()).status).toBe('cancelled')
    expect(received).toBe('')
    expect(await readdir(directory)).toEqual([])
    expect((await download()).status).toBe('saved')
    const url=new URL(received,server.origin)
    expect(url.pathname).toBe(request.apiPath)
    expect(Object.fromEntries(url.searchParams)).toEqual(request.query)
    expect(await readFile(target)).toEqual(bytes)
    expect((await download()).status).toBe('failed')
    expect(await readFile(target)).toEqual(bytes)
    for(const bad of ['receipt','hash','mime','cache','length'] as const){
      mode=bad;target=resolve(directory,bad+'.raw')
      expect((await download()).status).toBe('failed')
    }
    mode='raced';target=resolve(directory,'raced.raw')
    expect((await download()).status).toBe('failed')
    expect(await readFile(target,'utf8')).toBe('existing user file')
    expect((await readdir(directory)).sort()).toEqual(['full-mr.raw','raced.raw'])
    await manager.shutdown()
  })

  it('cancels selected device CSV before requesting and saves only its frozen exact site selection',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:'/api/v2/integer/catalog/device-archive/export',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId,mode:'selected',selected_ids:'9007199254740993,2'},suggestedName:'selected.csv'}
    const directory=await tempDirectory(),target=resolve(directory,'selected.csv')
    const payload=Buffer.from('设备名称\r\n测试\r\n','utf8')
    const fetchImpl=vi.fn<typeof fetch>().mockResolvedValue(new Response(payload,{headers:{'Content-Type':'text/csv','Content-Length':String(payload.length)}}))
    const dialog={showSaveDialog:vi.fn(async()=>({canceled:true,filePath:target}))}
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:'http://127.0.0.1:43123',apiToken:'x'.repeat(48)})},
      dialog,window:{},pathRegistry:new GrantedPathRegistry(),fetchImpl})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('cancelled')
    expect(fetchImpl).not.toHaveBeenCalled()
    expect(await readdir(directory)).toEqual([])
    expect(()=>validatePersistentArtifactRequest(request,{...scope,siteId:'9'})).toThrow()
    dialog.showSaveDialog.mockResolvedValueOnce({canceled:false,filePath:target})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('saved')
    const url=new URL(String(fetchImpl.mock.calls[0][0]))
    expect(Object.fromEntries(url.searchParams)).toEqual(request.query)
    expect(await readFile(target)).toEqual(payload)
    await manager.shutdown()
  })
  it('cancels or saves only the exact scoped blank device XLSX template',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:'/api/v2/integer/catalog/devices/batch-create/template',
      query:{site_id:scope.siteId,requested_launch_id:scope.launchId},suggestedName:'设备导入模板.xlsx'}
    for(const query of [{...request.query,site_id:'9'},{...request.query,site_id:'08'},
      {...request.query,requested_launch_id:'wrong'},{...request.query,path:'forbidden'}])
      expect(()=>validatePersistentArtifactRequest({...request,query},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,suggestedName:'template.csv'},scope)).toThrow()
    const bytes=Buffer.from('bounded template response')
    const directory=await tempDirectory(),target=resolve(directory,'设备模板.xlsx')
    const fetchImpl=vi.fn<typeof fetch>(async()=>new Response(bytes,{headers:{'Cache-Control':'no-store',
      'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','Content-Length':String(bytes.length)}}))
    const dialog={showSaveDialog:vi.fn(async()=>({canceled:true,filePath:target}))}
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:'http://127.0.0.1:18199',apiToken:'a'.repeat(48)})},
      dialog,window:{},pathRegistry:new GrantedPathRegistry(),fetchImpl,exclusivePublication:true})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('cancelled')
    expect(fetchImpl).not.toHaveBeenCalled()
    dialog.showSaveDialog.mockResolvedValueOnce({canceled:false,filePath:target})
    const result=await manager.download(validatePersistentArtifactRequest(request,scope))
    expect(result).toMatchObject({status:'saved',sizeBytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')})
    expect(await readFile(target)).toEqual(bytes)
    expect(fetchImpl.mock.calls[0]?.[0]).toContain('/api/v2/integer/catalog/devices/batch-create/template?')
    await manager.shutdown()
  })

  it.each(['format','oversized','missing-length'] as const)('rejects a device XLSX template with %s before publishing a file',async failure=>{
    const directory=await tempDirectory(),target=resolve(directory,'template.xlsx')
    const headers:Record<string,string>={'Cache-Control':'no-store',
      'Content-Type':failure==='format'?'text/html':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
    if(failure!=='missing-length')headers['Content-Length']=failure==='oversized'?'65537':'5'
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:'http://127.0.0.1:18199',apiToken:'a'.repeat(48)})},
      dialog:{showSaveDialog:async()=>({canceled:false,filePath:target})},window:{},pathRegistry:new GrantedPathRegistry(),
      fetchImpl:vi.fn(async()=>new Response('12345',{headers})),exclusivePublication:true})
    const result=await manager.download({apiPath:'/api/v2/integer/catalog/devices/batch-create/template',
      query:{site_id:'8',requested_launch_id:'a'.repeat(32)},suggestedName:'template.xlsx'})
    expect(result).toMatchObject({status:'failed',errorCode:'FILE_INTEGRITY_MISMATCH'})
    expect(await readdir(directory)).toEqual([])
    await manager.shutdown()
  })
  it('uses system Downloads, remembers selected directories, and ignores cancellation or missing directories', async () => {
    const root = await tempDirectory()
    let remembered: unknown = null
    const selected = resolve(root, 'saved.cfg')
    const dialog = { showSaveDialog: vi.fn(async (_window: unknown, _settings: { defaultPath: string }) => ({ canceled: false, filePath: selected })) }
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:18199', apiToken: 'a'.repeat(48) }) },
      dialog, window: {}, pathRegistry: new GrantedPathRegistry(), fetchImpl: vi.fn(async () => new Response('data')),
      downloadsDirectory: () => root,
      uiPreferenceStore: { get: async () => remembered, set: async (_key, value) => { remembered = value } },
    })
    const request = { apiPath: `/api/terminal/sftp/transfers/${'a'.repeat(32)}/file`, suggestedName: 'saved.cfg' }
    expect((await manager.download(request)).status).toBe('saved')
    expect(dialog.showSaveDialog.mock.calls[0]?.[1]).toMatchObject({ defaultPath: selected })
    expect(remembered).toBe(root)
    dialog.showSaveDialog.mockResolvedValue({ canceled: true, filePath: '' })
    await manager.download(request)
    expect(remembered).toBe(root)
    remembered = resolve(root, 'missing-folder')
    await manager.download(request)
    expect(dialog.showSaveDialog.mock.calls[2]?.[1]).toMatchObject({ defaultPath: selected })
    await manager.shutdown()
  })
  it('saves an actual terminal SFTP endpoint with verified bytes and hash', async () => {
    const payload = Buffer.alloc(2 * 1024 * 1024 + 17, 0x61)
    const sha256 = createHash('sha256').update(payload).digest('hex')
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200, { 'Content-Type': 'application/octet-stream', 'Content-Length': payload.length })
      response.end(payload)
    })
    const directory = await tempDirectory()
    const target = resolve(directory, '中文配置.cfg')
    const manager = downloadManager(server.origin, 's'.repeat(48), target, {}, new GrantedPathRegistry())
    const result = await manager.download({ apiPath: '/api/terminal/sftp/transfers/0123456789abcdef0123456789abcdef/file', suggestedName: '中文配置.cfg', expectedSizeBytes: payload.length, expectedSha256: sha256 })
    expect(result).toMatchObject({ status: 'saved', sizeBytes: payload.length, sha256 })
    expect(await readFile(target)).toEqual(payload)
  })

  it('exports exact native rail base-data CSV to a user-selected file and rejects wrong scope/format',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request={apiPath:'/api/v2/integer/catalog/rail-base-data/export',query:{site_id:'8',requested_launch_id:scope.launchId,category:'vehicles'},suggestedName:'rail.csv'}
    expect(()=>validatePersistentArtifactRequest({...request,query:{...request.query,category:'history'}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,query:{...request.query,site_id:'9'}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,suggestedName:'rail.exe'},scope)).toThrow()
    const bytes=Buffer.from('局点,车号\n测试,Train-A\n')
    const dir=await tempDirectory(),target=resolve(dir,'rail.csv')
    const server=await loopbackServer((req,res)=>{
      expect(req.url).toContain('category=vehicles')
      res.writeHead(200,{'Cache-Control':'no-store','Content-Length':bytes.length,'Content-Type':'text/csv'})
      res.end(bytes)
    })
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog:{showSaveDialog:async()=>({canceled:false,filePath:target})},window:{},pathRegistry:new GrantedPathRegistry(),exclusivePublication:true})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('saved')
    expect(await readFile(target)).toEqual(bytes)
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('failed')
    expect(await readFile(target)).toEqual(bytes)
  })

  it('exports only bounded exact native switch optical History pages with verified JSON and exclusive save',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const query={site_id:scope.siteId,requested_launch_id:scope.launchId,device_id:'17',address_id:'21',interface:'GE1/0/1',
      from_ns:'1000000000',before_ns:'2000000000',task_ids:'31,32',session_ids:'41,42',receipt_sha256s:'b'.repeat(64)+','+'c'.repeat(64)}
    const request={apiPath:'/api/v2/integer/catalog/switch-port-inventory/optical-history/export',query,suggestedName:'switch-optical-page.json'}
    for(const change of [{site_id:'9'},{interface:'  GE1/0/1'},{before_ns:'1000000000'},
      {task_ids:'31,31'},{session_ids:'41'},{receipt_sha256s:'wrong'},{device_id:'9223372036854775808'},{unexpected:'yes'}])
      expect(()=>validatePersistentArtifactRequest({...request,query:{...query,...change}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,suggestedName:'switch-optical-page.csv'},scope)).toThrow()
    const bytes=Buffer.from('{"model":"netconsole-v2-integer","items":[]}', 'utf8')
    const digest=createHash('sha256').update(bytes).digest('hex')
    const directory=await tempDirectory(),target=resolve(directory,request.suggestedName)
    let mode:'valid'|'digest'|'mime'|'cache'='valid'
    const server=await loopbackServer((_req,res)=>{
      res.writeHead(200,{'Cache-Control':mode==='cache'?'public':'no-store','Content-Length':bytes.length,
        'Content-Type':mode==='mime'?'text/plain':'application/json',
        'x-netconsole-switch-optical-page-sha256':mode==='digest'?'0'.repeat(64):digest})
      res.end(bytes)
    })
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog:{showSaveDialog:async()=>({canceled:false,filePath:target})},window:{},pathRegistry:new GrantedPathRegistry()})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('saved')
    expect(await readFile(target)).toEqual(bytes)
    for(const failure of ['digest','mime','cache'] as const){
      mode=failure
      expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('failed')
      expect(await readFile(target)).toEqual(bytes)
    }
    await manager.shutdown()
  })

  it('uses exact native persistent product scope, verifies Raw and never replaces selected workbook or raced path',async()=>{
    const scope={siteId:'19',launchId:'a'.repeat(32)}
    const query={site_id:scope.siteId,requested_launch_id:scope.launchId}
    const request={apiPath:'/api/v2/integer/catalog/fit-ap-inventory/export',query:{...query,ac_id:'17',mode:'selected',selected_ids:'8,9'},suggestedName:'report.xlsx'}
    expect(()=>validatePersistentArtifactRequest({...request,destinationPath:'C:/test/report.xlsx'},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...request,query:{...request.query,site_id:'20'}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({apiPath:'/api/terminal/quick-buttons/export',suggestedName:'old.json'},scope)).toThrow()
    const bytes=Buffer.from('xlsx test bounded payload')
    const directory=await tempDirectory(),target=resolve(directory,'report.xlsx')
    const tracksideRequests: URLSearchParams[] = []
    const server=await loopbackServer(async(req,res)=>{
      expect(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()]).toBe('f'.repeat(48))
      const url = new URL(req.url ?? '/', 'http://localhost')
      if (url.pathname === '/api/v2/integer/catalog/trackside-ap/export') {
        const version = url.searchParams.get('expected_optical_settings_version')
        tracksideRequests.push(url.searchParams)
        if (version === 'none' || version === 'd'.repeat(64)) {
          res.writeHead(409).end()
          return
        }
      }
      if(req.url?.startsWith('/api/v2/integer/heartbeat/history?')){
        const payload=Buffer.from('raw heartbeat output\r\n')
        res.writeHead(200,{'Cache-Control':'no-store','Content-Length':payload.length,'Content-Type':'application/octet-stream',
          'x-netconsole-raw-receipt-sha256':'b'.repeat(64),'x-netconsole-raw-payload-sha256':createHash('sha256').update(payload).digest('hex')})
        res.end(payload);return
      }
      if(req.url?.includes('/raw')){
        const payload=Buffer.from('raw evidence')
        res.writeHead(200,{'Cache-Control':'no-store','Content-Length':payload.length,'Content-Type':'text/plain',
          'x-netconsole-raw-receipt-sha256':'a'.repeat(64),'x-netconsole-raw-payload-sha256':createHash('sha256').update(payload).digest('hex')})
        res.end(payload);return
      }
      if(req.url?.includes('selected_ids=8%2C9'))await writeFile(target,'raced file')
      res.writeHead(200,{'Cache-Control':'no-store','Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','Content-Length':bytes.length})
      res.end(bytes)
    })
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
       dialog:{showSaveDialog:async()=>({canceled:false,filePath:target})},window:{},pathRegistry:new GrantedPathRegistry(),exclusivePublication:true})
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('failed')
    expect(await readFile(target,'utf8')).toBe('raced file')
    expect((await manager.download(validatePersistentArtifactRequest(request,scope))).status).toBe('failed')
    expect(await readFile(target,'utf8')).toBe('raced file')
    await rm(target)
    expect((await manager.download(validatePersistentArtifactRequest({...request,query:{...query,ac_id:'17',mode:'all'}},scope))).status).toBe('saved')
    expect(await readFile(target)).toEqual(bytes)
    await rm(target)
    const observation={apiPath:'/api/v2/integer/catalog/ac-fit-ap-resources/export',suggestedName:'report.xlsx',
      query:{...query,ac_id:'17',address_id:'21',role:'BACKUP',address:'192.0.2.15',source_id:'2',generation_id:'3',observed_at_ns:'101',evidence:'a'.repeat(64)}}
    expect(()=>validatePersistentArtifactRequest({...observation,query:{...observation.query,evidence:'bad'}},scope)).toThrow()
    expect((await manager.download(validatePersistentArtifactRequest(observation,scope))).status).toBe('saved')
    expect(await readFile(target)).toEqual(bytes)
    await rm(target)
    const trackside={apiPath:'/api/v2/integer/catalog/trackside-ap/export',suggestedName:'report.xlsx',query:{...query,mode:'selected',selected_ids:'21,22'}}
    expect(()=>validatePersistentArtifactRequest({...trackside,query:{...trackside.query,station:'wrong'}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...trackside,query:{...query,mode:'filtered'}},scope)).toThrow()
    const filtered={...trackside,query:{...query,mode:'filtered',organization_id:'21',
      optical_state:'not_observed',association_state:'ambiguous'}}
    expect(validatePersistentArtifactRequest(filtered,scope).query).toEqual(filtered.query)
    expect(()=>validatePersistentArtifactRequest({...trackside,query:{...trackside.query,optical_state:'observed'}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...filtered,query:{...filtered.query,optical_state:'offline'}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...filtered,query:{...query,mode:'filtered',optical_state:'observed'}},scope)).toThrow()

    const search = { ...trackside, query: { ...query, mode: 'filtered', query: 'GE1/0/1' } }
    const planning = { ...trackside, query: { ...query, mode: 'filtered', planning_state: 'not_recorded' } }
    const version = 'e'.repeat(64)
    const anomaly = { ...trackside, query: { ...query, mode: 'filtered', optical_anomaly_only: '1', expected_optical_settings_version: version } }
    expect(validatePersistentArtifactRequest(search, scope).query).toEqual(search.query)
    expect(validatePersistentArtifactRequest(planning, scope).query).toEqual(planning.query)
    expect(validatePersistentArtifactRequest(anomaly, scope).query).toEqual(anomaly.query)
    const disabledAnomaly = { ...filtered, query: { ...filtered.query, optical_anomaly_only: '0' } }
    expect(validatePersistentArtifactRequest(disabledAnomaly, scope).query).toEqual(disabledAnomaly.query)
    for (const filter of [{ ap_name: 'AP' }, { station: '车站' }, { station_id: '21' }, { organization_id: '21', include_descendants: '1' }]) {
      const scopedQuery = { ...query, mode: 'filtered', ...filter }
      expect(validatePersistentArtifactRequest({ ...trackside, query: scopedQuery }, scope).query).toEqual(scopedQuery)
    }
    for (const invalid of [
      { ...trackside.query, query: 'GE1/0/1' },
      { ...trackside.query, planning_state: 'segment_recorded' },
      { ...search.query, query: ' ' },
      { ...search.query, query: 'a'.repeat(201) },
      { ...planning.query, planning_state: 'unplanned_online' },
      { ...trackside.query, optical_anomaly_only: '1', expected_optical_settings_version: version },
      { ...anomaly.query, selected_ids: '21' },
      { ...anomaly.query, mode: 'all' },
      { ...anomaly.query, optical_anomaly_only: '0' },
      { ...filtered.query, optical_anomaly_only: '2' },
      { ...query, mode: 'filtered', optical_anomaly_only: '1' },
      { ...anomaly.query, expected_optical_settings_version: 'none' },
    ]) {
      expect(() => validatePersistentArtifactRequest({ ...trackside, query: invalid }, scope)).toThrow()
    }

    expect(validatePersistentArtifactRequest(trackside,scope).query).toEqual(trackside.query)
    const withVersion = (version: string) => ({ ...trackside, query: { ...trackside.query, expected_optical_settings_version: version } })
    const filteredWithoutThreshold = { ...search, query: { ...search.query, expected_optical_settings_version: 'none' } }
    expect(await manager.download(validatePersistentArtifactRequest(withVersion('none'), scope))).toMatchObject({ status: 'failed' })
    expect(await manager.download(validatePersistentArtifactRequest(filteredWithoutThreshold, scope))).toMatchObject({ status: 'failed' })
    await expect(readFile(target)).rejects.toMatchObject({ code: 'ENOENT' })
    for (const version of ['', 'D'.repeat(64), 'a'.repeat(63)]) {
      expect(() => validatePersistentArtifactRequest(withVersion(version), scope)).toThrow()
    }
    expect(await manager.download(validatePersistentArtifactRequest(withVersion('d'.repeat(64)), scope))).toMatchObject({ status: 'failed' })
    await expect(readFile(target)).rejects.toMatchObject({ code: 'ENOENT' })
    expect((await manager.download(validatePersistentArtifactRequest(withVersion('e'.repeat(64)), scope))).status).toBe('saved')
    expect(await readFile(target)).toEqual(bytes)
    await rm(target)
    const combined = { ...search, query: { ...search.query, planning_state: 'segment_recorded', expected_optical_settings_version: 'e'.repeat(64) } }
    expect(await manager.download(validatePersistentArtifactRequest(combined, scope))).toMatchObject({ status: 'saved' })
    expect(await readFile(target)).toEqual(bytes)
    await rm(target)
    expect(await manager.download(validatePersistentArtifactRequest(anomaly, scope))).toMatchObject({ status: 'saved' })
    expect(tracksideRequests.map(params => Object.fromEntries(params))).toEqual([
      withVersion('none').query, filteredWithoutThreshold.query,
      withVersion('d'.repeat(64)).query, withVersion('e'.repeat(64)).query, combined.query, anomaly.query,
    ])
    expect(await readFile(target)).toEqual(bytes)
    await manager.shutdown()
    const rawTarget=resolve(directory,'task.raw')
    const raw=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
       dialog:{showSaveDialog:async()=>({canceled:false,filePath:rawTarget})},window:{},pathRegistry:new GrantedPathRegistry(),exclusivePublication:true})
    expect((await raw.download(validatePersistentArtifactRequest({apiPath:'/api/v2/integer/collection-history/12/raw',query,suggestedName:'task.raw'},scope))).status).toBe('saved')
    expect(await readFile(rawTarget,'utf8')).toBe('raw evidence')
    const heartbeatTarget=resolve(directory,'heartbeat-8-1.raw')
    const heartbeatRequest={apiPath:'/api/v2/integer/heartbeat/history',suggestedName:'heartbeat-8-1.raw',query:{site_id:'19',launch_id:'a'.repeat(32),prior_launch_id:'b'.repeat(32),run_id:'8',sequence:'1'}}
    expect(()=>validatePersistentArtifactRequest({...heartbeatRequest,query:{...heartbeatRequest.query,launch_id:'c'.repeat(32)}},scope)).toThrow()
    expect(()=>validatePersistentArtifactRequest({...heartbeatRequest,suggestedName:'heartbeat.txt'},scope)).toThrow()
    const heartbeat= new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog:{showSaveDialog:async()=>({canceled:false,filePath:heartbeatTarget})},window:{},pathRegistry:new GrantedPathRegistry(),exclusivePublication:true})
    expect((await heartbeat.download(validatePersistentArtifactRequest(heartbeatRequest,scope))).status).toBe('saved')
    expect(await readFile(heartbeatTarget,'utf8')).toBe('raw heartbeat output\r\n')
    await heartbeat.shutdown()
    await raw.shutdown()
  })

  it('rejects Heartbeat Raw with absent receipt metadata or a mismatched payload digest, and preserves Save As cancellation', async () => {
    const payload = Buffer.from('heartbeat evidence bytes\r\n')
    const payloadSha = createHash('sha256').update(payload).digest('hex')
    const server = await loopbackServer((request, response) => {
      const sequence = new URL(request.url ?? '/', 'http://localhost').searchParams.get('sequence')
      const headers: Record<string, string | number> = {
        'Cache-Control': 'no-store', 'Content-Length': payload.length, 'Content-Type': 'application/octet-stream',
        'x-netconsole-raw-receipt-sha256': 'c'.repeat(64),
        'x-netconsole-raw-payload-sha256': sequence === '2' ? 'd'.repeat(64) : payloadSha,
      }
      if (sequence === '3') delete headers['x-netconsole-raw-receipt-sha256']
      if (sequence === '4') delete headers['x-netconsole-raw-payload-sha256']
      response.writeHead(200, headers)
      response.end(payload)
    })
    const directory = await tempDirectory()
    let cancelled = false
    const fetchImpl = vi.fn<typeof fetch>((input, init) => fetch(input, init))
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'f'.repeat(48) }) },
      dialog: { showSaveDialog: async () => cancelled ? { canceled: true, filePath: '' } : { canceled: false, filePath: resolve(directory, 'heartbeat.raw') } },
      window: {}, pathRegistry: new GrantedPathRegistry(), exclusivePublication: true, fetchImpl,
    })
    const scope = { siteId: '19', launchId: 'a'.repeat(32) }
    const request = (sequence: string) => validatePersistentArtifactRequest({
      apiPath: '/api/v2/integer/heartbeat/history', suggestedName: `heartbeat-${sequence}.raw`,
      query: { site_id: scope.siteId, launch_id: scope.launchId, prior_launch_id: 'b'.repeat(32), run_id: '8', sequence },
    }, scope)

    for (const sequence of ['2', '3', '4']) {
      expect((await manager.download(request(sequence))).status).toBe('failed')
    }
    expect(await readdir(directory)).toEqual([])
    cancelled = true
    const fetchCallsBeforeCancel = fetchImpl.mock.calls.length
    expect((await manager.download(request('1'))).status).toBe('cancelled')
    expect(fetchImpl).toHaveBeenCalledTimes(fetchCallsBeforeCancel)
    expect(await readdir(directory)).toEqual([])
    await manager.shutdown()
  })

  it('streams from the managed non-8000 backend with the header token', async () => {
    const token = 'download-test-token-abcdefghijklmnopqrstuvwxyz'
    let requestUrl = ''
    let requestToken = ''
    const server = await loopbackServer((request, response) => {
      requestUrl = request.url || ''
      requestToken = String(request.headers[DESKTOP_SESSION_HEADER.toLowerCase()] || '')
      response.writeHead(200, { 'Content-Type': 'application/zip' })
      response.write('first-')
      response.end('second')
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'result.zip')
    const window = { loadURL: vi.fn() }
    const pathRegistry = new GrantedPathRegistry()
    const manager = downloadManager(server.origin, token, target, window, pathRegistry)

    const result = await manager.download({
      apiPath: '/api/file-management/downloads/task-1/file',
      query: { site_id: '宁波地铁10号线' },
      suggestedName: 'result.zip',
      expectedSizeBytes: 12,
      expectedSha256: createHash('sha256').update('first-second').digest('hex'),
    })

    expect(new URL(server.origin).port).not.toBe('8000')
    expect(requestUrl).toBe('/api/file-management/downloads/task-1/file?site_id=%E5%AE%81%E6%B3%A2%E5%9C%B0%E9%93%8110%E5%8F%B7%E7%BA%BF')
    expect(requestUrl).not.toContain(token)
    expect(requestToken).toBe(token)
    expect(result).toMatchObject({ status: 'saved', capabilityId: expect.stringMatching(/^[0-9a-f-]{36}$/) })
    expect(result).toMatchObject({
      fileName: 'result.zip',
      directoryLabel: '用户选择的目录',
      sizeBytes: 12,
      sha256: createHash('sha256').update('first-second').digest('hex'),
    })
    expect(result).not.toHaveProperty('savedPath')
    if (!result.capabilityId) throw new Error('download capability missing')
    expect(pathRegistry.requireCapability(result.capabilityId, 'artifact-download', 'open')).toBe(target)
    expect(pathRegistry.requireCapability(result.capabilityId, 'artifact-download', 'reveal')).toBe(target)
    await expect(readFile(target, 'utf8')).resolves.toBe('first-second')
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
    expect(window.loadURL).not.toHaveBeenCalled()
  })

  const nativeExport = {
    apiPath: '/api/v2/integer/unattended/history/export',
    query: { site_id: '19', requested_launch_id: 'a'.repeat(32), operation: 'HEARTBEAT',
      from_at: '2026-12-21T00:00:00.000Z', before_at: '2026-12-22T00:00:00.000Z', format: 'json',
      device_id: '17', address_id: '13' },
    suggestedName: 'netconsole-v2-unattended-heartbeat.json',
  }
  it.each([
    ['missing-length', { 'Content-Type': 'text/csv' }],
    ['wrong-type', { 'Content-Type': 'text/plain', 'Content-Length': '3' }],
  ] as const)('rejects native archive export integrity failure %s and preserves old file', async (_case, headers) => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200, headers)
      response.write('abc')
      response.end()
    })
    const directory = await tempDirectory()
    const target = resolve(directory, '设备档案.csv')
    await writeFile(target, 'old', 'utf8')
    const result = await downloadManager(server.origin, 'f'.repeat(48), target).download({
      apiPath: '/api/v2/integer/catalog/device-archive/export',
      query: { site_id: '19', requested_launch_id: 'a'.repeat(32), kind: 'switch' },
      suggestedName: '设备档案.csv',
    })
    expect(result.status).toBe('failed')
    expect(await readFile(target, 'utf8')).toBe('old')
    expect(await readdir(directory)).toEqual(['设备档案.csv'])
  })

  it('saves a real enrolled V2 export to the chosen destination using the server byte length', async () => {
    const payload = Buffer.from(JSON.stringify({facts: ['原始回采','历史记录']}))
    let requestedUrl = '', encoding = ''
    const server = await loopbackServer((request,response) => {
      requestedUrl = request.url || ''
      encoding = String(request.headers['accept-encoding'] || '')
      response.writeHead(200, {'Content-Type':'application/json','Content-Length':payload.length})
      response.end(payload)
    })
    const directory = await tempDirectory()
    const target = resolve(directory,'用户选择.json')
    await writeFile(target,'old','utf8')
    const manager=downloadManager(server.origin,'f'.repeat(48),target)
    const result=await manager.download(nativeExport)
    expect(result).toMatchObject({status:'saved',sizeBytes:payload.length,sha256:createHash('sha256').update(payload).digest('hex')})
    expect(await readFile(target)).toEqual(payload)
    const url=new URL(requestedUrl,server.origin)
    expect(url.pathname).toBe(nativeExport.apiPath)
    expect(Object.fromEntries(url.searchParams)).toEqual(nativeExport.query)
    expect(encoding).toBe('identity')
    expect(await readdir(directory)).toEqual(['用户选择.json'])
  })

  it.each([
    ['truncated', '9', ['abc']],
    ['overflow', '3', ['abc','d']],
    ['zero overflow', '0', ['x']],
    ['malformed length', '3e0', ['abc']],
    ['duplicate length', '3, 3', ['abc']],
    ['unsafe length', '9007199254740992', ['abc']],
  ] as const)('does not publish a %s native export without renderer-provided size', async (_label, declared, chunks) => {
    const directory=await tempDirectory()
    const target=resolve(directory,'existing.json')
    await writeFile(target,'original','utf8')
    const fetchImpl=vi.fn(async () => new Response(new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk))
        controller.close()
      },
    }),{headers:{'Content-Length':declared}}))
    const manager=new BackendDownloadManager({
      backend:{getRuntimeInfo:()=>({baseUrl:'http://127.0.0.1:18199',apiToken:'i'.repeat(48)})},
      dialog:{showSaveDialog:vi.fn(async()=>({canceled:false,filePath:target}))},window:{},
      pathRegistry:new GrantedPathRegistry(),fetchImpl,createTempId:()=> 'test-download',
    })
    expect(await manager.download(nativeExport)).toMatchObject({status:'failed',errorCode:'FILE_INTEGRITY_MISMATCH'})
    expect(await readFile(target,'utf8')).toBe('original')
    expect(await readdir(directory)).toEqual(['existing.json'])
  })

  it('preserves the old user artifact on an interrupted real V2 response', async () => {
    const server=await loopbackServer((_request,response)=>{
      response.writeHead(200,{'Content-Length':'1000'})
      response.write('partial')
      setTimeout(()=>response.destroy(),10)
    })
    const directory=await tempDirectory()
    const target=resolve(directory,'existing.json')
    await writeFile(target,'original','utf8')
    const manager=downloadManager(server.origin,'i'.repeat(48),target)
    expect(await manager.download(nativeExport)).toMatchObject({status:'failed'})
    expect(await readFile(target,'utf8')).toBe('original')
    expect(await readdir(directory)).toEqual(['existing.json'])
  })

  it('rejects encoded transport bytes and leaves a pre-existing unowned temp file alone', async () => {
    const directory=await tempDirectory()
    const target=resolve(directory,'existing.json')
    const temp=resolve(directory,'.existing.json.test-download.part')
    await writeFile(target,'original','utf8')
    await writeFile(temp,'unowned','utf8')
    const fetchImpl=vi.fn(async()=>new Response('new',{headers:{'Content-Length':'3','Content-Encoding':'gzip'}}))
    const manager=new BackendDownloadManager({
      backend:{getRuntimeInfo:()=>({baseUrl:'http://127.0.0.1:18199',apiToken:'i'.repeat(48)})},
      dialog:{showSaveDialog:vi.fn(async()=>({canceled:false,filePath:target}))},window:{},
      pathRegistry:new GrantedPathRegistry(),fetchImpl,createTempId:()=> 'test-download',
    })
    expect(await manager.download(nativeExport)).toMatchObject({status:'failed',errorCode:'FILE_INTEGRITY_MISMATCH'})
    fetchImpl.mockResolvedValueOnce(new Response('new',{status:206,headers:{'Content-Length':'3','Content-Range':'bytes 0-2/100'}}))
    expect(await manager.download(nativeExport)).toMatchObject({status:'failed',errorCode:'FILE_INTEGRITY_MISMATCH'})
    fetchImpl.mockResolvedValueOnce(new Response('new',{headers:{'Content-Length':'3'}}))
    expect(await manager.download(nativeExport)).toMatchObject({status:'failed'})
    expect(await readFile(target,'utf8')).toBe('original')
    expect(await readFile(temp,'utf8')).toBe('unowned')
    expect((await readdir(directory)).sort()).toEqual(['.existing.json.test-download.part','existing.json'])
  })

  it('rejects widened or malformed V2 export requests before the native save dialog', async () => {
    const directory=await tempDirectory()
    const dialog={showSaveDialog:vi.fn(async()=>({canceled:false,filePath:resolve(directory,'never.json')}))}
    const fetchImpl=vi.fn(async()=>new Response('unused'))
    const manager=new BackendDownloadManager({
      backend:{getRuntimeInfo:()=>({baseUrl:'http://127.0.0.1:18199',apiToken:'i'.repeat(48)})},
      dialog,window:{},pathRegistry:new GrantedPathRegistry(),fetchImpl,
    })
    for (const query of [
      {...nativeExport.query,operation:'QUICK_PING',device_id:''},
      {...nativeExport.query,operation:'QUICK_PING',address_id:''},
      {...nativeExport.query,operation:'MAKE_UP'},
      {...nativeExport.query,operation:'SYSLOG'}, // cannot silently widen a selected target
      {...nativeExport.query,site_id:'019'},
      {...nativeExport.query,requested_launch_id:'unknown'},
      {...nativeExport.query,device_id:'9223372036854775808'},
      {...nativeExport.query,from_at:'2026-02-30T00:00:00.000Z'},
      {...nativeExport.query,before_at:'2026-12-20T00:00:00.000Z'},
      {...nativeExport.query,before_at:'2027-02-01T00:00:00.000Z'},
      {...nativeExport.query,path:'C:/forbidden'},
    ]) await expect(manager.download({...nativeExport,query})).rejects.toThrow()
    await expect(manager.download({...nativeExport,suggestedName:'output.zip'})).rejects.toThrow()
    await expect(manager.download({...nativeExport,apiPath:nativeExport.apiPath+'?site_id=19'})).rejects.toThrow()
    expect(dialog.showSaveDialog).not.toHaveBeenCalled()
    expect(fetchImpl).not.toHaveBeenCalled()
  })

  it('saves an allowed remote binary while withholding open and reveal actions', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200, { 'Content-Type': 'application/octet-stream' })
      response.end('firmware')
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'firmware.bin')
    const pathRegistry = new GrantedPathRegistry()
    const manager = downloadManager(server.origin, 'b'.repeat(48), target, {}, pathRegistry)

    const result = await manager.download({
      apiPath: '/api/file-management/downloads/task-binary/file',
      suggestedName: '设备固件.bin',
    })

    expect(result).toMatchObject({ status: 'saved' })
    expect(result).not.toHaveProperty('capabilityId')
    await expect(readFile(target, 'utf8')).resolves.toBe('firmware')
  })

  it.each([
    ['firmware.bin', 'firmware.conf'],
    ['README', 'README.bin'],
    ['capture.vendor-format', 'capture.other-format'],
    ['archive.tar.gz', 'archive.zip.gz'],
  ])('rejects changing the Artifact type from %s to %s before download', async (suggestedName, selectedName) => {
    const directory = await tempDirectory()
    const fetchImpl = vi.fn<typeof fetch>()
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:43123', apiToken: 't'.repeat(48) }) },
      dialog: { showSaveDialog: vi.fn(async () => ({ canceled: false, filePath: resolve(directory, selectedName) })) },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl,
    })

    await expect(manager.download({
      apiPath: '/api/file-management/downloads/task-type/file',
      suggestedName,
    })).resolves.toMatchObject({
      status: 'failed',
      errorCode: 'FILE_TYPE_MISMATCH',
      error: '保存文件类型与 Artifact 不一致。',
    })
    expect(fetchImpl).not.toHaveBeenCalled()
    expect(await readdir(directory)).toEqual([])
  })

  it('returns cancelled without contacting the backend', async () => {
    const fetchImpl = vi.fn<typeof fetch>()
    const showSaveDialog = vi.fn(async () => ({ canceled: true }))
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:43123', apiToken: 'x'.repeat(48) }) },
      dialog: { showSaveDialog },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl,
    })

    const taskWindow = { kind: 'task' }
    await expect(manager.download({
      apiPath: '/api/file-management/downloads/task-1/file',
      suggestedName: 'devices.xlsx',
    }, taskWindow)).resolves.toEqual({ status: 'cancelled' })
    expect(showSaveDialog).toHaveBeenCalledWith(taskWindow, expect.objectContaining({ defaultPath: 'devices.xlsx' }))
    expect(fetchImpl).not.toHaveBeenCalled()
  })

  it('restores and focuses the calling window before opening Save As', async () => {
    let minimized = true
    let visible = false
    const window = {
      id: 17,
      isDestroyed: vi.fn(() => false),
      isMinimized: vi.fn(() => minimized),
      isVisible: vi.fn(() => visible),
      isFocused: vi.fn(() => true),
      restore: vi.fn(() => { minimized = false }),
      show: vi.fn(() => { visible = true }),
      focus: vi.fn(),
    }
    const showSaveDialog = vi.fn(async () => ({ canceled: true }))
    const logger = vi.fn()
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:43123', apiToken: 'x'.repeat(48) }) },
      dialog: { showSaveDialog },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl: vi.fn<typeof fetch>(),
      logger,
    })

    await expect(manager.download({
      apiPath: '/api/device-management/exports/task-parent/download',
      query: { artifact_id: 'artifact-parent' },
      suggestedName: '设备表.csv',
    }, window)).resolves.toEqual({ status: 'cancelled' })

    expect(window.restore).toHaveBeenCalledOnce()
    expect(window.show).toHaveBeenCalledOnce()
    expect(window.focus).toHaveBeenCalledOnce()
    expect(showSaveDialog).toHaveBeenCalledWith(window, expect.any(Object))
    expect(logger).toHaveBeenCalledWith(
      'ARTIFACT_SAVE_DIALOG_PARENT',
      'route=device_management window_id=17 visible=true focused=true minimized=false',
    )
    expect(logger).toHaveBeenCalledWith('ARTIFACT_SAVE_DIALOG_CANCELLED', 'route=device_management')
  })

  it('fails closed and removes the committed file when final stat does not match', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200)
      response.end('verified-content')
    })
    const directory = await tempDirectory()
    const target = resolve(directory, '设备表.csv')
    const logger = vi.fn()
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'v'.repeat(48) }) },
      dialog: { showSaveDialog: vi.fn(async () => ({ canceled: false, filePath: target })) },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      statImpl: vi.fn(async () => ({ isFile: () => true, size: 1 })),
      logger,
    })

    await expect(manager.download({
      apiPath: '/api/device-management/exports/task-verify/download',
      query: { artifact_id: 'artifact-verify' },
      suggestedName: '设备表.csv',
    })).resolves.toMatchObject({
      status: 'failed',
      errorCode: 'FILE_INTEGRITY_MISMATCH',
    })
    expect(await readdir(directory)).toEqual([])
    expect(logger).toHaveBeenCalledWith(
      'ARTIFACT_SAVE_FAILED',
      expect.stringContaining('error_code=FILE_INTEGRITY_MISMATCH'),
    )
  })

  it('saves to an explicitly granted save path without opening a second dialog', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200, { 'Content-Type': 'application/xml' })
      response.end('<NameTable Version="3.0" />')
    })
    const directory = await tempDirectory()
    const target = resolve(directory, '线路名称表.nam')
    const pathRegistry = new GrantedPathRegistry()
    pathRegistry.grant(target, 'save')
    const dialog = { showSaveDialog: vi.fn() }
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'o'.repeat(48) }) },
      dialog,
      window: {},
      pathRegistry,
    })

    await expect(manager.download({
      apiPath: '/api/ac-management/fit-aps/omnipeek/artifacts/artifact-1/download',
      suggestedName: '线路名称表.nam',
      destinationPath: target,
    })).resolves.toMatchObject({ status: 'saved' })
    expect(dialog.showSaveDialog).not.toHaveBeenCalled()
    await expect(readFile(target, 'utf8')).resolves.toContain('NameTable')
  })

  it('rejects an ungranted destination path without opening a dialog or contacting the backend', async () => {
    const directory = await tempDirectory()
    const target = resolve(directory, '未授权.csv')
    const dialog = { showSaveDialog: vi.fn() }
    const fetchImpl = vi.fn<typeof fetch>()
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:43123', apiToken: 'u'.repeat(48) }) },
      dialog,
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl,
    })

    await expect(manager.download({
      apiPath: '/api/device-management/exports/task-ungranted/download',
      query: { artifact_id: 'artifact-ungranted' },
      suggestedName: '未授权.csv',
      destinationPath: target,
    })).resolves.toMatchObject({ status: 'failed' })
    expect(dialog.showSaveDialog).not.toHaveBeenCalled()
    expect(fetchImpl).not.toHaveBeenCalled()
  })

  it('preserves a file created after Save As while the Artifact is downloading', async () => {
    let finishResponse: (() => void) | undefined
    let markStarted: (() => void) | undefined
    const started = new Promise<void>((resolvePromise) => { markStarted = resolvePromise })
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200)
      response.write('artifact-')
      finishResponse = () => response.end('content')
      markStarted?.()
    })
    const directory = await tempDirectory()
    const target = resolve(directory, '竞态设备表.csv')
    const pathRegistry = new GrantedPathRegistry()
    await pathRegistry.grantSavePath(target)
    const dialog = { showSaveDialog: vi.fn() }
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: server.origin, apiToken: 'r'.repeat(48) }) },
      dialog,
      window: {},
      pathRegistry,
    })

    const download = manager.download({
      apiPath: '/api/device-management/exports/task-race/download',
      query: { artifact_id: 'artifact-race' },
      suggestedName: '竞态设备表.csv',
      destinationPath: target,
    })
    await started
    await writeFile(target, 'other-program', 'utf8')
    finishResponse?.()

    await expect(download).resolves.toMatchObject({
      status: 'failed',
      errorCode: 'SAVE_TARGET_CHANGED',
      error: '目标文件在导出期间发生变化，请重新选择保存位置。',
    })
    await expect(readFile(target, 'utf8')).resolves.toBe('other-program')
    expect(dialog.showSaveDialog).not.toHaveBeenCalled()
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
  })

  it('uses the trackside AP artifact name as the save dialog default', async () => {
    const fetchImpl = vi.fn<typeof fetch>()
    const showSaveDialog = vi.fn(async () => ({ canceled: true }))
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:43123', apiToken: 'x'.repeat(48) }) },
      dialog: { showSaveDialog },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl,
    })
    const expectedName = '宁波地铁12号线_轨旁AP业务_20260721_234501.xlsx'
    const taskWindow = { kind: 'trackside-task' }

    await expect(manager.download({
      apiPath: '/api/rail-transit/trackside-ap-business/artifacts/artifact-1/download',
      suggestedName: expectedName,
    }, taskWindow)).resolves.toEqual({ status: 'cancelled' })
    expect(showSaveDialog).toHaveBeenCalledWith(taskWindow, expect.objectContaining({ defaultPath: expectedName }))
    expect(fetchImpl).not.toHaveBeenCalled()
  })

  it('preserves an existing target when HTTP fails', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(503)
      response.end('unavailable')
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'existing.zip')
    await writeFile(target, 'original', 'utf8')
    const manager = downloadManager(server.origin, 'y'.repeat(48), target)

    const result = await manager.download({
      apiPath: '/api/file-management/downloads/task-2/file',
      suggestedName: 'existing.zip',
    })

    expect(result.status).toBe('failed')
    await expect(readFile(target, 'utf8')).resolves.toBe('original')
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
  })

  it('atomically replaces an existing target only after a successful stream', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200)
      response.end('replacement')
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'existing.zip')
    await writeFile(target, 'original', 'utf8')
    const manager = downloadManager(server.origin, 'r'.repeat(48), target)

    const result = await manager.download({
      apiPath: '/api/file-management/downloads/task-replace/file',
      suggestedName: 'existing.zip',
    })

    expect(result.status).toBe('saved')
    await expect(readFile(target, 'utf8')).resolves.toBe('replacement')
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
  })

  it('allows only one active download for the same final path', async () => {
    let finishResponse: (() => void) | undefined
    let requestCount = 0
    let markRequestStarted: (() => void) | undefined
    const requestStarted = new Promise<void>((resolvePromise) => {
      markRequestStarted = resolvePromise
    })
    const server = await loopbackServer((_request, response) => {
      requestCount += 1
      response.writeHead(200)
      response.write('first')
      finishResponse = () => response.end('-complete')
      markRequestStarted?.()
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'same-target.zip')
    const manager = downloadManager(server.origin, 'l'.repeat(48), target)

    const first = manager.download({
      apiPath: '/api/file-management/downloads/task-first/file',
      suggestedName: 'same-target.zip',
    })
    await requestStarted
    await expect(manager.download({
      apiPath: '/api/file-management/downloads/task-second/file',
      suggestedName: 'same-target.zip',
    })).resolves.toMatchObject({
      status: 'failed',
      errorCode: 'DOWNLOAD_IN_PROGRESS',
      error: '该目标文件已有下载正在进行。',
    })
    finishResponse?.()

    await expect(first).resolves.toMatchObject({ status: 'saved' })
    expect(requestCount).toBe(1)
    await expect(readFile(target, 'utf8')).resolves.toBe('first-complete')
  })

  it('removes the temporary file when the response stream is interrupted', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200, { 'Content-Length': '1000' })
      response.write('partial')
      setTimeout(() => response.destroy(), 10)
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'interrupted.zip')
    const manager = downloadManager(server.origin, 'z'.repeat(48), target)

    const result = await manager.download({
      apiPath: '/api/file-management/downloads/task-3/file',
      suggestedName: 'interrupted.zip',
    })

    expect(result.status).toBe('failed')
    await expect(readFile(target)).rejects.toThrow()
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
  })

  it('deletes the partial file and preserves the target when SHA-256 does not match', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200, { 'Content-Length': '8' })
      response.end('tampered')
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'integrity.csv')
    await writeFile(target, 'original', 'utf8')
    const manager = downloadManager(server.origin, 'i'.repeat(48), target)

    const result = await manager.download({
      apiPath: '/api/device-management/exports/task-integrity/download',
      query: { artifact_id: 'artifact-integrity' },
      suggestedName: 'integrity.csv',
      expectedSizeBytes: 8,
      expectedSha256: createHash('sha256').update('expected').digest('hex'),
    })

    expect(result).toEqual({
      status: 'failed',
      errorCode: 'FILE_INTEGRITY_MISMATCH',
      error: '文件完整性校验失败，请重新下载。',
    })
    await expect(readFile(target, 'utf8')).resolves.toBe('original')
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
  })

  it('aborts active downloads and removes partial files during desktop shutdown', async () => {
    let markRequestStarted: (() => void) | undefined
    const requestStarted = new Promise<void>((resolvePromise) => {
      markRequestStarted = resolvePromise
    })
    const server = await loopbackServer((_request, response) => {
      response.writeHead(200)
      response.write('partial')
      markRequestStarted?.()
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'shutdown.zip')
    const manager = downloadManager(server.origin, 's'.repeat(48), target)

    const download = manager.download({
      apiPath: '/api/file-management/downloads/task-shutdown/file',
      suggestedName: 'shutdown.zip',
    })
    await requestStarted
    await manager.shutdown()

    await expect(download).resolves.toMatchObject({ status: 'failed' })
    await expect(readFile(target)).rejects.toThrow()
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
    await expect(manager.download({
      apiPath: '/api/file-management/downloads/after-shutdown/file',
      suggestedName: 'after-shutdown.zip',
    })).resolves.toMatchObject({ status: 'failed' })
  })

  it('does not publish a verified native task Raw when shutdown wins before final publication',async()=>{
    const scope={siteId:'8',launchId:'a'.repeat(32)}
    const request=validatePersistentArtifactRequest({apiPath:'/api/v2/integer/tasks/history/71/raw',
      query:{site_id:'8',requested_launch_id:scope.launchId,session_id:'72',receipt_sha256:'b'.repeat(64)},
      suggestedName:'shutdown-history.raw'},scope)
    const bytes=Buffer.from([0,255,1,87])
    const server=await loopbackServer((req,res)=>{
      expect(req.headers[DESKTOP_SESSION_HEADER.toLowerCase()]).toBe('f'.repeat(48))
      res.writeHead(200,{'Cache-Control':'no-store','Content-Length':bytes.length,'Content-Type':'application/octet-stream',
        'x-netconsole-raw-receipt-sha256':'b'.repeat(64),'x-netconsole-raw-payload-sha256':createHash('sha256').update(bytes).digest('hex')})
      res.end(bytes)
    })
    const directory=await tempDirectory(),target=resolve(directory,'shutdown-history.raw')
    let shutting:Promise<void>|undefined
    const manager=new BackendDownloadManager({backend:{getRuntimeInfo:()=>({baseUrl:server.origin,apiToken:'f'.repeat(48)})},
      dialog:{showSaveDialog:async()=>({canceled:false,filePath:target})},window:{},pathRegistry:new GrantedPathRegistry(),exclusivePublication:true,
      logger:(event)=>{if(event==='ARTIFACT_DOWNLOAD_VERIFIED')shutting=manager.shutdown()}})
    const result=await manager.download(request)
    await shutting
    expect(shutting).toBeDefined()
    expect(result).toMatchObject({status:'failed'})
    expect(await readdir(directory)).toEqual([])
  })

  it('does not start a download when shutdown begins while the save dialog is open', async () => {
    const directory = await tempDirectory()
    const target = resolve(directory, 'pending-dialog.zip')
    const fetchImpl = vi.fn<typeof fetch>()
    let finishDialog: ((value: { canceled: boolean; filePath?: string }) => void) | undefined
    const dialogResult = new Promise<{ canceled: boolean; filePath?: string }>((resolvePromise) => {
      finishDialog = resolvePromise
    })
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:43123', apiToken: 'p'.repeat(48) }) },
      dialog: { showSaveDialog: vi.fn(() => dialogResult) },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl,
    })

    const download = manager.download({
      apiPath: '/api/file-management/downloads/task-pending-dialog/file',
      suggestedName: 'pending-dialog.zip',
    })
    await Promise.resolve()
    await manager.shutdown()
    finishDialog?.({ canceled: false, filePath: target })

    await expect(download).resolves.toMatchObject({ status: 'failed' })
    expect(fetchImpl).not.toHaveBeenCalled()
    expect(await readdir(directory)).toEqual([])
  })

  it('rejects non-API paths before opening a dialog', async () => {
    const dialog = { showSaveDialog: vi.fn() }
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'https://example.com', apiToken: 'x'.repeat(48) }) },
      dialog,
      window: {},
      pathRegistry: new GrantedPathRegistry(),
    })

    await expect(manager.download({
      apiPath: 'https://example.com/report.zip',
      suggestedName: 'report.zip',
    })).rejects.toThrow('safe relative /api path')
    expect(dialog.showSaveDialog).not.toHaveBeenCalled()
  })

  it('rejects an untrusted runtime origin before making a request', async () => {
    const directory = await tempDirectory()
    const target = resolve(directory, 'result.zip')
    const fetchImpl = vi.fn<typeof fetch>()
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'https://example.com', apiToken: 'x'.repeat(48) }) },
      dialog: { showSaveDialog: vi.fn(async () => ({ canceled: false, filePath: target })) },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl,
    })

    await expect(manager.download({
      apiPath: '/api/file-management/downloads/task-untrusted/file',
      suggestedName: 'result.zip',
    })).resolves.toMatchObject({ status: 'failed' })
    expect(fetchImpl).not.toHaveBeenCalled()
    expect(await readdir(directory)).toEqual([])
  })

  it('rejects backend redirects without replacing an existing target', async () => {
    const server = await loopbackServer((_request, response) => {
      response.writeHead(302, { Location: 'https://example.com/report.zip' })
      response.end()
    })
    const directory = await tempDirectory()
    const target = resolve(directory, 'existing.zip')
    await writeFile(target, 'original', 'utf8')
    const manager = downloadManager(server.origin, 'd'.repeat(48), target)

    await expect(manager.download({
      apiPath: '/api/file-management/downloads/task-redirect/file',
      suggestedName: 'existing.zip',
    })).resolves.toMatchObject({ status: 'failed' })
    await expect(readFile(target, 'utf8')).resolves.toBe('original')
    expect((await readdir(directory)).some((name) => name.endsWith('.part'))).toBe(false)
  })

  it('never accepts sensitive query fields or the active runtime token in a URL', async () => {
    const token = 'runtime-download-token-' + 'x'.repeat(32)
    const fetchImpl = vi.fn<typeof fetch>()
    const directory = await tempDirectory()
    const target = resolve(directory, 'result.zip')
    const manager = new BackendDownloadManager({
      backend: { getRuntimeInfo: () => ({ baseUrl: 'http://127.0.0.1:43123', apiToken: token }) },
      dialog: { showSaveDialog: vi.fn(async () => ({ canceled: false, filePath: target })) },
      window: {},
      pathRegistry: new GrantedPathRegistry(),
      fetchImpl,
    })

    await expect(manager.download({
      apiPath: '/api/file-management/downloads/task-4/file',
      query: { api_token: 'attempt' },
      suggestedName: 'result.zip',
    })).rejects.toThrow('download query key is invalid')
    await expect(manager.download({
      apiPath: '/api/file-management/downloads/task-4/file',
      query: { site_id: token },
      suggestedName: 'result.zip',
    })).resolves.toMatchObject({ status: 'failed' })
    await expect(manager.download({
      apiPath: `/api/file-management/downloads/${token}/file`,
      suggestedName: 'result.zip',
    })).resolves.toMatchObject({ status: 'failed' })
    const encodedToken = [...token]
      .map((character) => `%${character.charCodeAt(0).toString(16).padStart(2, '0')}`)
      .join('')
    await expect(manager.download({
      apiPath: `/api/file-management/downloads/${encodedToken}/file`,
      suggestedName: 'result.zip',
    })).resolves.toMatchObject({ status: 'failed' })
    expect(fetchImpl).not.toHaveBeenCalled()
  })
})

function downloadManager(
  origin: string,
  token: string,
  target: string,
  window: unknown = {},
  pathRegistry = new GrantedPathRegistry(),
): BackendDownloadManager {
  return new BackendDownloadManager({
    backend: { getRuntimeInfo: () => ({ baseUrl: origin, apiToken: token }) },
    dialog: { showSaveDialog: vi.fn(async () => ({ canceled: false, filePath: target })) },
    window,
    pathRegistry,
    createTempId: () => 'test-download',
  })
}

async function tempDirectory(): Promise<string> {
  const directory = await mkdtemp(resolve(tmpdir(), 'netconsole-download-test-'))
  cleanup.push(() => rm(directory, { recursive: true, force: true }))
  return directory
}

async function loopbackServer(
  handler: (request: IncomingMessage, response: ServerResponse) => void,
): Promise<{ origin: string }> {
  const server = createServer(handler)
  await new Promise<void>((resolvePromise, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolvePromise)
  })
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('loopback test server did not bind')
  if (address.port === 8000) {
    await new Promise<void>((resolvePromise) => server.close(() => resolvePromise()))
    return loopbackServer(handler)
  }
  cleanup.push(() => new Promise<void>((resolvePromise) => server.close(() => resolvePromise())))
  return { origin: `http://127.0.0.1:${address.port}` }
}
