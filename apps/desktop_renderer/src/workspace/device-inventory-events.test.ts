// @vitest-environment happy-dom

import { describe, expect, it, vi } from 'vitest'
import { notifyDeviceInventoryChanged, observeDeviceInventoryChanged } from './device-inventory-events'

describe('device inventory events', () => {
  it('notifies the current window and supports removing the listener', () => {
    const listener = vi.fn()
    const stop = observeDeviceInventoryChanged(listener)
    const detail = { siteId: 'site-a', deletedDeviceUuids: ['device-1'] }

    notifyDeviceInventoryChanged(detail)
    expect(listener).toHaveBeenCalledWith(detail)

    stop()
    notifyDeviceInventoryChanged(detail)
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('carries sparse device updates without requiring a deletion payload', () => {
    const listener = vi.fn()
    const stop = observeDeviceInventoryChanged(listener)
    const detail = { siteId: 'site-a', updatedDeviceUuids: ['device-2'] }

    notifyDeviceInventoryChanged(detail)
    expect(listener).toHaveBeenCalledWith(detail)
    stop()
  })
})
