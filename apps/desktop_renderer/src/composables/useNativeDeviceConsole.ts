import { getRuntimeConfig } from '../platform/runtime'
import { activeSiteContext, siteContextState } from '../stores/siteContext'
import { useWorkspaceStore } from '../stores/workspace'
import { validIntegerId } from '../api/v2IntegerCatalog'
import type { NativeTerminalScope } from '../api/v2NativeTerminal'

export interface NativeDeviceConsoleTarget {
  deviceId: string | number
  addressId?: string | number
  role?: 'PRIMARY' | 'BACKUP'
}

export function currentNativeConsoleScope(): NativeTerminalScope | undefined {
  const config = getRuntimeConfig()
  const binding = config.integerPersistentReadOnly
  const context = activeSiteContext.value
  if (config.hostType !== 'electron' || config.v2RuntimeTerminal !== true || !binding
    || siteContextState.value!=='ready' || context?.siteId !== binding.siteId || context.revision !== binding.launchId) return
  return { siteId: binding.siteId, launchId: binding.launchId }
}

export async function openNativeDeviceConsole(scope: NativeTerminalScope, target: NativeDeviceConsoleTarget) {
  const current = currentNativeConsoleScope()
  if (current?.siteId !== scope.siteId || current.launchId !== scope.launchId) return
  const validTarget=(value:string|number)=>typeof value==='number'&&!Number.isSafeInteger(value)?false:validIntegerId(String(value))
  if(!validTarget(target.deviceId)||target.addressId!==undefined&&!validTarget(target.addressId)||
     target.role!==undefined&&!['PRIMARY','BACKUP'].includes(target.role))throw new Error('终端目标身份无效')
  const workspace = useWorkspaceStore()
  const returnTabId = workspace.activeTabId
  const query = new URLSearchParams({
    site_id: scope.siteId,
    terminal_launch: scope.launchId,
    terminal_device: String(target.deviceId),
  })
  if (target.addressId !== undefined) query.set('terminal_address', String(target.addressId))
  if (target.role) query.set('terminal_role', target.role)
  const tab = await workspace.openOrActivateRoute(`/console?${query}`)
  if (returnTabId && returnTabId !== tab.id) workspace.setTabReturnTarget(tab.id, returnTabId)
}
