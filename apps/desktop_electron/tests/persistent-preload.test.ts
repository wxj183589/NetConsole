import { expect,it,vi } from 'vitest'
import { DESKTOP_IPC, V2_MESH_PREVIEW_IPC } from '../src/shared/bridge'
const ipc=vi.hoisted(()=>({invoke:vi.fn(async(): Promise<unknown>=>({success:true})),send:vi.fn(),on:vi.fn(),removeListener:vi.fn(),expose:vi.fn()}))
vi.mock('electron',()=>({contextBridge:{exposeInMainWorld:ipc.expose},ipcRenderer:ipc}))
it('actual persistent product preload exposes bounded clipboard write and report IPC but never reads clipboard',async()=>{
  await import('../src/preload/persistent-catalog')
  expect(ipc.expose).toHaveBeenCalledOnce()
  const [name,bridge]=ipc.expose.mock.calls[0] as unknown as [string,Record<string,(arg:unknown)=>unknown>]
  expect(name).toBe('netconsoleDesktop')
  expect(bridge.readClipboardText).toBeUndefined()
  expect(bridge.ipcRenderer).toBeUndefined()
  await bridge.startV2DeviceDiagnosticBatch({ targets: [{ device_id: '31', address_id: '41' }] })
  expect(ipc.invoke).toHaveBeenLastCalledWith('netconsole:v2-catalog:device-diagnostic-batch', {
    targets: [{ device_id: '31', address_id: '41' }],
  })
  await bridge.writeClipboardText('AP 名称\t主地址')
  expect(ipc.invoke).toHaveBeenLastCalledWith(DESKTOP_IPC.writeClipboardText,'AP 名称\t主地址')
  expect(()=>bridge.writeClipboardText('')).toThrow()
  expect(()=>bridge.writeClipboardText('x'.repeat(1_000_001))).toThrow()
  expect(()=>bridge.writeClipboardText('x\0y')).toThrow()
  expect(ipc.invoke).toHaveBeenCalledTimes(2)
  const requested={apiPath:'/api/v2/integer/catalog/device-archive/export',query:{site_id:'8',requested_launch_id:'a'.repeat(32)},suggestedName:'report.csv'}
  await bridge.downloadBackendResource(requested)
  expect(ipc.invoke).toHaveBeenLastCalledWith(DESKTOP_IPC.downloadBackendResource,requested)
  const saveRequest={deviceId:'9007199254740994',addressId:'41'}
  await bridge.startV2ConfigSaveForce(saveRequest)
  expect(ipc.invoke).toHaveBeenLastCalledWith('netconsole:v2-catalog:config-save-force',saveRequest)
  expect(()=>bridge.startV2ConfigSaveForce({...saveRequest,command:'save force'})).toThrow()
  expect(()=>bridge.startV2ConfigSaveForce({...saveRequest,addressId:'9223372036854775808'})).toThrow()
  expect(ipc.invoke).toHaveBeenCalledTimes(4)
})

it('forwards only bounded MESH checkpoint metadata through the persistent preload', async () => {
  await import('../src/preload/persistent-catalog')
  const [, bridge] = ipc.expose.mock.calls[0] as unknown as [string, Record<string, (arg?: unknown) => unknown>]
  const checkpoint = {
    version: 1, expiresAt: Date.now() + 1_000, gzip: true, raw_size: 4, expanded_size: 256,
    next_preview_offset: 64, raw_sha256: 'a'.repeat(64), content_sha256: 'b'.repeat(64),
  }
  ipc.invoke.mockClear()
  await bridge.loadV2MeshPreviewCheckpoint()
  expect(ipc.invoke).toHaveBeenLastCalledWith(V2_MESH_PREVIEW_IPC.load)
  await bridge.saveV2MeshPreviewCheckpoint(checkpoint)
  expect(ipc.invoke).toHaveBeenLastCalledWith(V2_MESH_PREVIEW_IPC.save, checkpoint)
  for (const invalid of [
    { siteId: '42' }, { source_path: 'log.gz' }, { launch_id: 'a'.repeat(32) },
    { raw_sha256: 'bad' }, { next_preview_offset: 256 }, { raw_size: 0 }, { version: 0 },
  ]) expect(() => bridge.saveV2MeshPreviewCheckpoint({ ...checkpoint, ...invalid })).toThrow()
  expect(ipc.invoke).toHaveBeenCalledTimes(2)
  await bridge.saveV2MeshPreviewCheckpoint(null)
  expect(ipc.invoke).toHaveBeenLastCalledWith(V2_MESH_PREVIEW_IPC.save, null)
})

it('receives Backend build identity through the existing app info channel', async () => {
  await import('../src/preload/persistent-catalog')
  const [, bridge] = ipc.expose.mock.calls[0] as unknown as [string, Record<string, () => unknown>]
  const version = '1.6.0-dev.0'
  const commit = 'a'.repeat(40)
  const appInfo = { version, platform: 'win32', isPackaged: true,
    backendBuild: { status: 'VERIFIED', buildId: version + '+' + commit, version, commit } }
  ipc.invoke.mockResolvedValueOnce(appInfo)
  expect(await bridge.getAppInfo()).toEqual(appInfo)
  expect(ipc.invoke).toHaveBeenLastCalledWith(DESKTOP_IPC.getAppInfo)
})
