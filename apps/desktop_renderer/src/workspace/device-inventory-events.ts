export const DEVICE_INVENTORY_CHANGED_EVENT = 'netconsole:device-inventory-changed'
const CHANNEL_NAME = 'netconsole-device-inventory'

export interface DeviceInventoryChangedDetail {
  siteId: string
  deletedDeviceUuids?: string[]
  updatedDeviceUuids?: string[]
}

let channel: BroadcastChannel | undefined

function inventoryChannel(): BroadcastChannel | undefined {
  if (typeof BroadcastChannel === 'undefined') return undefined
  if (!channel) channel = new BroadcastChannel(CHANNEL_NAME)
  return channel
}

export function notifyDeviceInventoryChanged(detail: DeviceInventoryChangedDetail): void {
  window.dispatchEvent(new CustomEvent<DeviceInventoryChangedDetail>(DEVICE_INVENTORY_CHANGED_EVENT, { detail }))
  inventoryChannel()?.postMessage(detail)
}

export function observeDeviceInventoryChanged(listener: (detail: DeviceInventoryChangedDetail) => void): () => void {
  const onWindow = (event: Event) => listener((event as CustomEvent<DeviceInventoryChangedDetail>).detail)
  const remoteChannel = inventoryChannel()
  const onRemote = (event: MessageEvent<DeviceInventoryChangedDetail>) => listener(event.data)
  window.addEventListener(DEVICE_INVENTORY_CHANGED_EVENT, onWindow)
  remoteChannel?.addEventListener('message', onRemote)
  return () => {
    window.removeEventListener(DEVICE_INVENTORY_CHANGED_EVENT, onWindow)
    remoteChannel?.removeEventListener('message', onRemote)
  }
}
