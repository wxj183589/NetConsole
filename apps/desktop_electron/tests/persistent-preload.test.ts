import { expect,it,vi } from 'vitest'
import { DESKTOP_IPC } from '../src/shared/bridge'
const ipc=vi.hoisted(()=>({invoke:vi.fn(async()=>({success:true})),send:vi.fn(),on:vi.fn(),removeListener:vi.fn(),expose:vi.fn()}))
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
