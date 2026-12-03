import { afterEach, describe, expect, it, vi } from 'vitest'

import { executeDeviceMaintenance, getBatchRefresh, getDeviceDetailSection, getDeviceEditProfile, getDeviceInterfaceDetail, getDeviceMaintenanceOptions, getDeviceOverview, getDeviceTerminalPreflight, listDevices, patchDeviceMaintenance, previewDeviceImport, previewDeviceMaintenance, retryDeviceMaintenance } from './deviceManagement'

describe('device detail API client', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('serializes repeated values in list filters without replacing legacy single-value params', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ items: [], total: 0 }) })
    vi.stubGlobal('fetch', fetchMock)

    await listDevices({
      group_values: ['__ungrouped__', '12'], vendor_values: ['H3C', 'ZTE'],
      project_phase_values: ['phase_1', 'phase_2'], work_scope_status_values: ['included'],
      connection_status_values: ['REACHABLE', 'ERROR'],
      work_scope_status: 'all', page: 2, page_size: 20,
    })

    const url = new URL(String(fetchMock.mock.calls[0][0]), 'http://localhost')
    expect(url.pathname).toBe('/api/device-management/devices')
    expect(url.searchParams.getAll('group_values')).toEqual(['__ungrouped__', '12'])
    expect(url.searchParams.getAll('vendor_values')).toEqual(['H3C', 'ZTE'])
    expect(url.searchParams.getAll('project_phase_values')).toEqual(['phase_1', 'phase_2'])
    expect(url.searchParams.getAll('work_scope_status_values')).toEqual(['included'])
    expect(url.searchParams.getAll('connection_status_values')).toEqual(['REACHABLE', 'ERROR'])
    expect(url.searchParams.get('work_scope_status')).toBe('all')
    expect(url.searchParams.get('page')).toBe('2')
  })

  it('keeps overview and paginated section requests separate', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)

    await getDeviceOverview('device/1')
    await getDeviceDetailSection('device/1', 'interfaces', {
      page: 2,
      page_size: 20,
      search: 'Gigabit',
      status: 'PHYSICAL_DOWN',
      admin_status: 'up',
      physical_status: 'down',
      protocol_status: 'down',
      media_type: 'optical',
      sort_by: 'description',
      sort_order: 'desc',
    })

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/device-management/devices/device%2F1/overview',
      '/api/device-management/devices/device%2F1/interfaces?page=2&page_size=20&search=Gigabit&status=PHYSICAL_DOWN&admin_status=up&physical_status=down&protocol_status=down&media_type=optical&sort_by=description&sort_order=desc',
    ])
  })

  it('uses the formal interface detail path-segment route', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)
    const controller = new AbortController()

    await getDeviceInterfaceDetail('device/1', 'GigabitEthernet 1/0/1', controller.signal)

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/device-management/devices/device%2F1/interfaces/GigabitEthernet%201%2F0%2F1',
      expect.objectContaining({ credentials: 'same-origin', signal: expect.any(AbortSignal) }),
    )
    expect(fetchMock.mock.calls[0][1].signal).not.toBe(controller.signal)
  })

  it('loads the narrow edit profile route', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)
    const controller = new AbortController()

    await getDeviceEditProfile('device/1', controller.signal)

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/device-management/devices/device%2F1/edit-profile',
      expect.objectContaining({ credentials: 'same-origin', signal: expect.any(AbortSignal) }),
    )
    expect(fetchMock.mock.calls[0][1].signal).not.toBe(controller.signal)
  })

  it('uses preview-confirm-execute endpoints for archive batch maintenance', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)

    await getDeviceMaintenanceOptions()
    await patchDeviceMaintenance('device/1', { base_revision: '6', fields: { name: '交换机 01' } })
    await previewDeviceMaintenance({ device_uuids: ['device-1'], fields: { project_phase: 'phase_2' } })
    await executeDeviceMaintenance({ preview_id: 'preview/1', base_revision: '7', explicit_confirmation: true })
    await retryDeviceMaintenance('batch/1')

    expect(fetchMock.mock.calls.map(call => call[0])).toEqual([
      '/api/device-management/devices/maintenance-options',
      '/api/device-management/devices/device%2F1/maintenance',
      '/api/device-management/devices/batch-maintenance/preview',
      '/api/device-management/devices/batch-maintenance/execute',
      '/api/device-management/devices/batch-maintenance/batch%2F1/retry',
    ])
    expect(fetchMock.mock.calls[1][1]).toEqual(expect.objectContaining({
      method: 'PATCH', body: JSON.stringify({ base_revision: '6', fields: { name: '交换机 01' } }),
    }))
    expect(fetchMock.mock.calls[2][1]).toEqual(expect.objectContaining({
      method: 'POST', body: JSON.stringify({ device_uuids: ['device-1'], fields: { project_phase: 'phase_2' } }),
    }))
  })

  it('keeps optical severity and task status transport enums separate', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)

    await getDeviceDetailSection('device-1', 'optical', { page: 1, page_size: 20, status: 'warning' })
    await getDeviceDetailSection('device-1', 'tasks', { page: 1, page_size: 20, status: 'RUNNING' })

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/device-management/devices/device-1/transceivers?page=1&page_size=20&severity=warning',
      '/api/device-management/devices/device-1/tasks?page=1&page_size=20&status=RUNNING',
    ])
  })

  it('serializes repeated section filters while keeping the section route stable', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)

    await getDeviceDetailSection('device-1', 'interfaces', {
      admin_status: ['up', 'down'], media_type: ['optical', 'copper'],
    })

    const url = new URL(String(fetchMock.mock.calls[0][0]), 'http://localhost')
    expect(url.pathname).toBe('/api/device-management/devices/device-1/interfaces')
    expect(url.searchParams.getAll('admin_status')).toEqual(['up', 'down'])
    expect(url.searchParams.getAll('media_type')).toEqual(['optical', 'copper'])
  })

  it('queries a batch refresh by its opaque encoded id', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)

    await getBatchRefresh('batch/1')

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/device-management/batch-refreshes/batch%2F1',
      expect.objectContaining({ credentials: 'same-origin' }),
    )
  })

  it('preflights external terminals with semantic device targets only', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)

    await getDeviceTerminalPreflight(['device-1', 'device-2'], 'securecrt')

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/device-management/external-terminal/preflight',
      expect.objectContaining({
        method: 'POST',
        credentials: 'same-origin',
        body: JSON.stringify({ device_uuids: ['device-1', 'device-2'], terminal_type: 'securecrt' }),
      }),
    )
  })

  it('sends the explicit site-IP match strategy and update mode with import preview', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)
    const file = new File(['设备名称,主用地址\nA,192.0.2.1'], 'devices.csv', { type: 'text/csv' })

    await previewDeviceImport(file, 'SITE_PRIMARY_IP', 'UPDATE_ONLY')

    const options = fetchMock.mock.calls[0][1] as RequestInit
    const body = options.body as FormData
    expect(fetchMock.mock.calls[0][0]).toBe('/api/device-management/imports/preview')
    expect(body.get('file')).toBe(file)
    expect(body.get('match_strategy')).toBe('SITE_PRIMARY_IP')
    expect(body.get('write_mode')).toBe('UPDATE_ONLY')
  })
})
