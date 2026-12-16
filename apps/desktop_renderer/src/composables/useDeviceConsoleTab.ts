import { activeSiteContext } from '../stores/siteContext'
import { useWorkspaceStore } from '../stores/workspace'
import type { WorkspaceTab } from '../workspace/types'

export interface DeviceConsoleTarget {
  deviceUuid: string
  deviceName?: string | null
  primaryAddress?: string | null
  protocol?: 'SSH' | 'TELNET' | null
  temporaryFitAp?: {
    acDeviceUuid: string
    apUuid: string
  }
}

function safeHint(value: string | null | undefined, maxLength = 160): string {
  return String(value || '')
    .replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, maxLength)
}

export function useDeviceConsoleTab(): {
  openDeviceConsoleTab: (target?: DeviceConsoleTarget) => Promise<WorkspaceTab>
} {
  async function openDeviceConsoleTab(target?: DeviceConsoleTarget): Promise<WorkspaceTab> {
    // Resolve the store at interaction time. Several shared consumers render in
    // isolation (including detail cards and diagnostics); mounting them must not
    // require a workspace Pinia instance until the console action is invoked.
    const workspace = useWorkspaceStore()
    const returnTabId = workspace.activeTabId
    const query = new URLSearchParams()
    const siteId = safeHint(activeSiteContext.value?.siteId, 128)
    const deviceUuid = safeHint(target?.deviceUuid, 128)
    const deviceName = safeHint(target?.deviceName)
    const primaryAddress = safeHint(target?.primaryAddress, 128)
    const protocol = target?.protocol === 'SSH' || target?.protocol === 'TELNET' ? target.protocol : ''
    const temporaryFitAp = target?.temporaryFitAp
    const acDeviceUuid = safeHint(temporaryFitAp?.acDeviceUuid, 128)
    const apUuid = safeHint(temporaryFitAp?.apUuid, 128)

    if (siteId) query.set('site_id', siteId)
    if (deviceUuid) query.set('device_uuid', deviceUuid)
    if (deviceName) query.set('device_name', deviceName)
    if (primaryAddress) query.set('primary_address', primaryAddress)
    if (protocol) query.set('protocol', protocol)
    if (acDeviceUuid && apUuid) {
      query.set('temporary_fit_ap', '1')
      query.set('fit_ap_ac_id', acDeviceUuid)
      query.set('fit_ap_id', apUuid)
      query.set('temporary_fit_ap_reopen', String(Date.now()))
    }

    const route = query.size ? `/console?${query}` : '/console'
    const tab = await workspace.openOrActivateRoute(route)
    if (returnTabId) workspace.setTabReturnTarget(tab.id, returnTabId)
    workspace.updateTabTitle(deviceName ? `控制台 · ${deviceName}` : '控制台', tab.id)
    return tab
  }

  return { openDeviceConsoleTab }
}
