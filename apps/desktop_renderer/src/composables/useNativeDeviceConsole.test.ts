// @vitest-environment happy-dom
import { vi,it,expect,afterEach } from 'vitest'
import { setActiveSiteContext,clearSiteContext } from '../stores/siteContext'
const m=vi.hoisted(()=>({open:vi.fn(),returnTarget:vi.fn(),launch:'a'.repeat(32)}))
vi.mock('../platform/runtime',()=>({getRuntimeConfig:()=>({hostType:'electron',v2RuntimeTerminal:true,integerPersistentReadOnly:{siteId:'7',launchId:m.launch}})}))
vi.mock('../stores/workspace',()=>({useWorkspaceStore:()=>({activeTabId:'previous',openOrActivateRoute:m.open,setTabReturnTarget:m.returnTarget})}))
import { openNativeDeviceConsole } from './useNativeDeviceConsole'
afterEach(()=>{clearSiteContext();vi.clearAllMocks()})
it('uses only exact scoped integer native terminal URL keys and rejects out-of-range identity before navigation',async()=>{
  const scope={siteId:'7',launchId:m.launch}
  setActiveSiteContext({site_id:'7',display_name:'V2',revision:m.launch})
  m.open.mockResolvedValue({id:'native-terminal'})
  await openNativeDeviceConsole(scope,{deviceId:'9223372036854775807',addressId:'12',role:'BACKUP'})
  const query=new URL(m.open.mock.calls[0]![0],'http://localhost').searchParams
  expect(Object.fromEntries(query)).toEqual({site_id:'7',terminal_launch:m.launch,terminal_device:'9223372036854775807',terminal_address:'12',terminal_role:'BACKUP'})
  expect(query.has('device_uuid')).toBe(false)
  expect(m.returnTarget).toHaveBeenCalledWith('native-terminal','previous')
  await expect(openNativeDeviceConsole(scope,{deviceId:'9223372036854775808'})).rejects.toThrow()
  await expect(openNativeDeviceConsole(scope,{deviceId:10,addressId:'01'})).rejects.toThrow()
  await openNativeDeviceConsole({...scope,launchId:'b'.repeat(32)},{deviceId:10})
  expect(m.open).toHaveBeenCalledTimes(1)
})
