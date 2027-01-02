import type { IntegerCatalogOrganization, IntegerWireId } from '../../api/v2IntegerCatalog'

export interface OrganizationTreeItem { id: string; label: string; children: OrganizationTreeItem[] }

export function supportsManagementAddressChange(kind: string): boolean {
  return kind === 'switch' || kind === 'mr' || kind === 'ac' || kind === 'other'
}

export function identity(value: IntegerWireId | null): string {
  if (value === null) return ''
  if (typeof value === 'number' && (!Number.isSafeInteger(value) || value <= 0)) throw new Error('设备身份数据无效')
  if (!/^[1-9][0-9]{0,18}$/.test(String(value)) || BigInt(value) > 9223372036854775807n) throw new Error('设备身份数据无效')
  return String(value)
}
export function organizationTree(items: IntegerCatalogOrganization[]): OrganizationTreeItem[] {
  const byId = new Map<string, OrganizationTreeItem>()
  const parents = new Map<string, string>()
  for (const item of items) {
    const id = identity(item.org_id)
    if (byId.has(id)) throw new Error('组织结构身份重复')
    byId.set(id, { id, label: item.retired ? item.name + "（已退役）" : item.name, children: [] })
    parents.set(id, identity(item.parent_org_id))
  }
  const root: OrganizationTreeItem[] = []
  const verified = new Set<string>()
  for (const [id, node] of byId) {
    let parent = parents.get(id)!
    if (!parent) { root.push(node); verified.add(id); continue }
    const visited = new Set([id])
    while (parent && !verified.has(parent)) {
      if (visited.has(parent) || !byId.has(parent)) throw new Error('组织结构关系无效')
      visited.add(parent)
      parent = parents.get(parent)!
    }
    for (const checked of visited) verified.add(checked)
    byId.get(parents.get(id)!)!.children.push(node)
  }
  return root
}


/** No renderer or URL flag can confer a write capability. */
function inventoryScopedReady(value: unknown, site: string, launch: string): value is Record<string, unknown> {
  if (!value || typeof value !== 'object') return false
  const ready = value as Record<string, unknown>
  try {
    return ready.model === 'netconsole-v2-integer' && ready.schema_version === 1
      && ready.status === 'ready' && ready.profile === 'persistent-readonly'
      && ready.launch_id === launch
      && (typeof ready.site_id === 'string' || typeof ready.site_id === 'number')
      && identity(ready.site_id) === site
  } catch { return false }
}

export function inventoryWriteReady(value: unknown, site: string, launch: string, metadataOnly = false): boolean {
  return inventoryScopedReady(value, site, launch)
    && (value.write_enabled === true || metadataOnly && value.metadata_edit_enabled === true)
}

export function inventoryOrganizationRenameReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.organization_rename_enabled === true
}

export function inventoryDeviceCreateReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.device_create_enabled === true
}


export function inventoryDeviceRetireReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.device_retire_enabled === true
}

export function inventoryDeviceReplacementReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.device_replacement_enabled === true
}

export function inventoryPrimaryAddressChangeReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.device_primary_address_change_enabled === true
}

export function inventoryBackupAddressChangeReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.device_backup_address_change_enabled === true
}

export function inventoryManagementAddressRoleSwapReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch)
    && value.metadata_edit_enabled === true && value.device_management_address_role_swap_enabled === true
}


export function inventoryBackupAddReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.device_backup_add_enabled === true
}


export function inventoryOrganizationCreateReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.organization_create_enabled === true
}


export function inventoryPrimaryAddReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.device_primary_add_enabled === true
}


export function inventoryOrganizationRemoveReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.organization_retire_unused_enabled === true
}

export function inventoryDeviceBatchOrganizationReady(value:unknown,site:string,launch:string):boolean {
  return inventoryScopedReady(value,site,launch)&&value.device_batch_organization_enabled===true
}
export function inventoryDeviceBatchRetireReady(value:unknown,site:string,launch:string):boolean {
  return inventoryScopedReady(value,site,launch)&&value.device_batch_retire_enabled===true
}
export function inventoryDeviceBatchCreateReady(value:unknown,site:string,launch:string):boolean {
  return inventoryScopedReady(value,site,launch)&&value.device_batch_create_enabled===true
}
export function inventoryPortCreateReady(value:unknown,site:string,launch:string):boolean {
  return inventoryScopedReady(value,site,launch)&&value.device_port_create_enabled===true
}
export function inventoryFitApControllerCreateReady(value:unknown,site:string,launch:string):boolean {
  return inventoryScopedReady(value,site,launch)&&value.fit_ap_controller_create_enabled===true
}

export function inventoryFitApControllerReplaceReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.fit_ap_controller_replace_enabled === true
}

export function inventoryOrganizationMoveReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value, site, launch) && value.organization_move_enabled === true
}

export function inventoryPortBatchCreateReady(value: unknown, site: string, launch: string): boolean {
  return inventoryScopedReady(value,site,launch)&&value.device_port_batch_create_enabled===true
}

// Dedicated archives are site-local. A bare integer or legacy UUID without
// an explicit site cannot be interpreted on another site's catalog.
export function scopedDeviceArchiveIdentity(site: unknown, device: unknown) {
  if(typeof site !== 'string' || typeof device !== 'string') return undefined
  try { return { siteId:identity(site), deviceId:identity(device) } } catch { return undefined }
}
export function scopedDeviceArchiveRoute(site: string, device: IntegerWireId) {
  const target=scopedDeviceArchiveIdentity(site,identity(device))
  if(!target) throw new Error('设备档案局点身份无效')
  return {name:'device-detail',params:{deviceId:target.deviceId},query:{site_id:target.siteId}}
}
