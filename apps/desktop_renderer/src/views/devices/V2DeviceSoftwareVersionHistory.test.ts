// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createHash, webcrypto } from 'node:crypto'
import V2DeviceSoftwareVersionHistory from './V2DeviceSoftwareVersionHistory.vue'
import { getDeviceSoftwareVersionHistory, replayDeviceSoftwareVersionRaw } from '../../api/v2DeviceSoftwareVersion'
import { downloadBackendResource } from '../../platform/runtime'

vi.mock('../../api/v2DeviceSoftwareVersion', async importOriginal => ({
  ...await importOriginal<typeof import('../../api/v2DeviceSoftwareVersion')>(),
  getDeviceSoftwareVersionHistory: vi.fn(), replayDeviceSoftwareVersionRaw: vi.fn(),
}))
vi.mock('../../platform/runtime', () => ({
  downloadBackendResource: vi.fn(),
  getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: { siteId: scope.siteId, launchId: launch } }),
  resolveApiUrl: (path: string) => 'http://localhost' + path,
}))

const launch = 'a'.repeat(32)
const scope = { siteId: '7', launchId: launch, deviceId: '9007199254740993', addressId: '9007199254740994' }
const first = {
  task_id: '9007199254740997', session_id: '9007199254740998', site_id: '7', device_id: scope.deviceId,
  address_id: scope.addressId, source_id: '9007199254740999', generation_id: '9007199254741001', role: 'BACKUP' as const,
  observed_at_ns: '1735689600000000000', evidence: 'b'.repeat(64), software_version: 'Comware 7.1.070',
  software_major: '7', software_release: '7.1.070', raw_receipt_sha256: 'c'.repeat(64),
}
const second = { ...first, task_id: '9007199254741002', observed_at_ns: '1735689599000000000', software_version: 'Comware 7.2.000' }
const responseScope = { site_id: scope.siteId, launch_id: scope.launchId, device_id: scope.deviceId, address_id: scope.addressId }
const wrappers: ReturnType<typeof mount>[] = []

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(getDeviceSoftwareVersionHistory)
    .mockResolvedValueOnce({ ...responseScope, items: [first], next_cursor: { observed_at_ns: first.observed_at_ns, task_id: first.task_id } })
    .mockResolvedValueOnce({ ...responseScope, items: [second], next_cursor: null })
  vi.mocked(replayDeviceSoftwareVersionRaw).mockResolvedValue(new TextEncoder().encode('display version\nComware 7.1.070'))
  vi.mocked(downloadBackendResource).mockResolvedValue({ status: 'saved' })
})
afterEach(() => {
  wrappers.splice(0).forEach(wrapper => wrapper.unmount())
  vi.unstubAllGlobals()
})

describe('device software version History', () => {
  it('reads exact target facts in bounded pages with a stable integer cursor', async () => {
    const wrapper = mount(V2DeviceSoftwareVersionHistory, { props: scope })
    wrappers.push(wrapper)
    await flushPromises()
    expect(getDeviceSoftwareVersionHistory).toHaveBeenLastCalledWith(
      scope.siteId, scope.launchId, scope.deviceId, scope.addressId,
      expect.objectContaining({ limit: 20, signal: expect.any(AbortSignal) }),
    )
    expect(wrapper.text()).toContain('Comware 7.1.070')
    expect(wrapper.text()).toContain(first.task_id)
    expect(wrapper.text()).toContain('b'.repeat(64))
    await wrapper.get('[data-testid="software-version-raw-replay-' + first.task_id + '"]').trigger('click')
    await flushPromises()
    expect(replayDeviceSoftwareVersionRaw).toHaveBeenCalledWith(
      { siteId: scope.siteId, launchId: scope.launchId }, first, expect.any(AbortSignal),
    )
    expect(wrapper.get('[data-testid="device-software-version-raw-preview"]').text()).toContain('Comware 7.1.070')
    await wrapper.get('[data-testid="software-version-raw-save-' + first.task_id + '"]').trigger('click')
    await flushPromises()
    expect(downloadBackendResource).toHaveBeenCalledWith(expect.objectContaining({
      apiPath: '/api/v2/integer/tasks/history/' + first.task_id + '/raw',
      query: {
        site_id: scope.siteId, requested_launch_id: scope.launchId,
        session_id: first.session_id, receipt_sha256: first.raw_receipt_sha256,
      },
      suggestedName: 'netconsole-v2-device-version-' + first.task_id + '.raw',
    }))
    await wrapper.get('[data-testid="device-software-version-history-next"]').trigger('click')
    await flushPromises()
    expect(getDeviceSoftwareVersionHistory).toHaveBeenLastCalledWith(
      scope.siteId, scope.launchId, scope.deviceId, scope.addressId,
      expect.objectContaining({ after: { observed_at_ns: first.observed_at_ns, task_id: first.task_id } }),
    )
    expect(wrapper.text()).toContain('Comware 7.2.000')
    expect(wrapper.find('[data-testid="device-software-version-history-next"]').exists()).toBe(false)
  })

  it('keeps the last verified facts when a same-target refresh fails', async () => {
    const wrapper = mount(V2DeviceSoftwareVersionHistory, { props: scope })
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.text()).toContain(first.task_id)

    vi.mocked(getDeviceSoftwareVersionHistory).mockReset()
      .mockRejectedValueOnce(new Error('History temporarily unavailable'))
    await wrapper.get('header button').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain(first.task_id)
    expect(wrapper.text()).toContain('History temporarily unavailable')
  })

  it.each([false, true])('retains same-task Raw on replay failure (History refresh failed: %s)', async historyFailed => {
    const wrapper = mount(V2DeviceSoftwareVersionHistory, { props: scope })
    wrappers.push(wrapper)
    await flushPromises()

    await wrapper.get('[data-testid="software-version-raw-replay-' + first.task_id + '"]').trigger('click')
    await flushPromises()
    const preview = wrapper.get('[data-testid="device-software-version-raw-preview"]').text()
    expect(preview).toContain('Comware 7.1.070')

    if (historyFailed) {
      vi.mocked(getDeviceSoftwareVersionHistory).mockReset()
        .mockRejectedValueOnce(new Error('History temporarily unavailable'))
      await wrapper.get('header button').trigger('click')
      await flushPromises()
      expect(wrapper.get('[role="alert"]').text()).toBe('History temporarily unavailable')
      expect(wrapper.get('[data-testid="device-software-version-raw-preview"]').text()).toBe(preview)
    }

    vi.mocked(replayDeviceSoftwareVersionRaw).mockRejectedValueOnce(new Error('Raw temporarily unavailable'))
    await wrapper.get('[data-testid="software-version-raw-replay-' + first.task_id + '"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="device-software-version-raw-preview"]').text()).toBe(preview)
    expect(wrapper.get('[role="alert"]').text()).toBe('Raw temporarily unavailable')

    await wrapper.get('[data-testid="software-version-raw-replay-' + first.task_id + '"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="device-software-version-raw-preview"]').text()).toBe(preview)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('clears the previous task Raw when a different task replay fails', async () => {
    const wrapper = mount(V2DeviceSoftwareVersionHistory, { props: scope })
    wrappers.push(wrapper)
    await flushPromises()
    await wrapper.get('[data-testid="device-software-version-history-next"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="software-version-raw-replay-' + first.task_id + '"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="device-software-version-raw-preview"]').exists()).toBe(true)

    vi.mocked(replayDeviceSoftwareVersionRaw).mockRejectedValueOnce(new Error('Another task Raw unavailable'))
    await wrapper.get('[data-testid="software-version-raw-replay-' + second.task_id + '"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="device-software-version-raw-preview"]').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toBe('Another task Raw unavailable')
  })

  it('clears the previous site Raw even when the new site has the same task ID', async () => {
    const wrapper = mount(V2DeviceSoftwareVersionHistory, { props: scope })
    wrappers.push(wrapper)
    await flushPromises()
    const replayButton = '[data-testid="software-version-raw-replay-' + first.task_id + '"]'
    await wrapper.get(replayButton).trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="device-software-version-raw-preview"]').exists()).toBe(true)

    vi.mocked(getDeviceSoftwareVersionHistory).mockReset().mockResolvedValueOnce({
      ...responseScope, site_id: '8', items: [{ ...first, site_id: '8' }], next_cursor: null,
    })
    await wrapper.setProps({ siteId: '8' })
    await flushPromises()
    expect(wrapper.find('[data-testid="device-software-version-raw-preview"]').exists()).toBe(false)

    vi.mocked(replayDeviceSoftwareVersionRaw).mockRejectedValueOnce(new Error('New site Raw unavailable'))
    await wrapper.get(replayButton).trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="device-software-version-raw-preview"]').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toBe('New site Raw unavailable')
  })

  it('does not retain facts from a previous device when the replacement read fails', async () => {
    const wrapper = mount(V2DeviceSoftwareVersionHistory, { props: scope })
    wrappers.push(wrapper)
    await flushPromises()
    expect(wrapper.text()).toContain(first.task_id)

    vi.mocked(getDeviceSoftwareVersionHistory).mockReset()
      .mockRejectedValue(new Error('replacement History unavailable'))
    await wrapper.setProps({ deviceId: '9007199254740995', addressId: '9007199254740996' })
    await flushPromises()

    expect(wrapper.text()).not.toContain(first.task_id)
    expect(wrapper.text()).toContain('replacement History unavailable')
  })

  it('verifies both the receipt binding and the Fact payload digest on the persisted Raw route', async () => {
    const api = await vi.importActual<typeof import('../../api/v2DeviceSoftwareVersion')>('../../api/v2DeviceSoftwareVersion')
    const payload = 'display version'
    const item = { ...first, evidence: createHash('sha256').update(payload).digest('hex') }
    const headers = {
      'cache-control': 'no-store',
      'content-type': 'application/octet-stream',
      'x-netconsole-raw-receipt-sha256': item.raw_receipt_sha256,
      'x-netconsole-raw-payload-sha256': item.evidence,
    }
    const fetchRaw = vi.fn()
      .mockResolvedValueOnce(new Response(payload, { headers }))
      .mockResolvedValueOnce(new Response(payload, { headers: { ...headers, 'x-netconsole-raw-receipt-sha256': item.evidence } }))
      .mockResolvedValueOnce(new Response('changed bytes', { headers }))
    vi.stubGlobal('fetch', fetchRaw)
    vi.stubGlobal('crypto', webcrypto)
    const signal = new AbortController().signal
    const bytes = await api.replayDeviceSoftwareVersionRaw(scope, item, signal)
    expect(new TextDecoder().decode(bytes)).toBe(payload)
    const url = new URL(fetchRaw.mock.calls[0]![0])
    expect(url.pathname).toBe('/api/v2/integer/tasks/history/' + item.task_id + '/raw')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      site_id: scope.siteId, requested_launch_id: scope.launchId,
      session_id: item.session_id, receipt_sha256: item.raw_receipt_sha256,
    })
    await expect(api.replayDeviceSoftwareVersionRaw(scope, item, signal)).rejects.toThrow('收据或事实摘要不匹配')
    await expect(api.replayDeviceSoftwareVersionRaw(scope, item, signal)).rejects.toThrow('字节摘要不匹配')
  })
})
