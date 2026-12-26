// @vitest-environment happy-dom
import { defineComponent, nextTick, reactive, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { IntegerCatalogOrganization } from '../../../api/v2IntegerCatalog'
import { useOrganizationInventoryCreate } from './useOrganizationInventoryCreate'

const mocks = vi.hoisted(() => ({
  ready: vi.fn(),
  confirm: vi.fn(),
  retire: vi.fn(),
  runtime: vi.fn(),
}))

vi.mock('../../../api/v2IntegerCatalog', () => ({ getIntegerRuntimeReady: mocks.ready }))
vi.mock('../../../api/v2OrganizationInventory', () => ({
  moveIntegerCatalogOrganization: vi.fn(),
  retireUnusedIntegerCatalogOrganization: mocks.retire,
  createIntegerCatalogOrganization: vi.fn(),
  renameIntegerCatalogOrganization: vi.fn(),
  updateIntegerCatalogOrganization: vi.fn(),
}))
vi.mock('../../../platform/runtime', () => ({ getRuntimeConfig: mocks.runtime }))
vi.mock('../../feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))

const site = '8'
const launch = 'a'.repeat(32)
const organization: IntegerCatalogOrganization = {
  org_id: 2, parent_org_id: 1, kind: 'station', name: '空组织', retired: false,
}

describe('useOrganizationInventoryCreate', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.runtime.mockReturnValue({ hostType: 'electron', integerPersistentReadOnly: { siteId: site, launchId: launch } })
    mocks.confirm.mockResolvedValue(true)
    mocks.retire.mockResolvedValue({ site_id: site, launch_id: launch, org_id: '2', retired: true })
  })

  it('reports revoked retirement capability after confirmation without dispatching a write', async () => {
    let readyCalls = 0
    mocks.ready.mockImplementation(() => {
      readyCalls += 1
      return Promise.resolve({
        model: 'netconsole-v2-integer', schema_version: 1, status: 'ready', profile: 'persistent-readonly',
        site_id: site, launch_id: launch,
        organization_retire_unused_enabled: readyCalls !== 2,
      })
    })

    const rows = ref([organization])
    const reload = vi.fn(async () => undefined)
    let writer!: ReturnType<typeof useOrganizationInventoryCreate>
    const scope = reactive({ expectedSiteId: site, expectedLaunchId: launch })
    const wrapper = mount(defineComponent({
      setup() {
        writer = useOrganizationInventoryCreate(scope, () => rows.value, reload, vi.fn())
        return () => null
      },
    }))

    await flushPromises()
    expect(writer.removeAuthorized.value).toBe(true)
    await writer.removeUnused(organization)
    await flushPromises()
    await nextTick()

    expect(reload).toHaveBeenCalledOnce()
    expect(mocks.retire).not.toHaveBeenCalled()
    expect(writer.notice.value).toEqual({
      type: 'warning',
      text: '未执行退役：当前局点的组织退役授权已失效或无法确认。',
    })
    wrapper.unmount()
  })
})
