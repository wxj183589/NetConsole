// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import { ElMessage } from 'element-plus'
import AcDeviceNameEditor from './AcDeviceNameEditor.vue'
import { getIntegerRuntimeReady, updateIntegerCatalogDevice } from '../../api/v2IntegerCatalog'
import { getIntegerInventoryDetail, type InventoryDetail } from '../../api/v2DeviceInventory'

vi.mock('../../api/v2IntegerCatalog', async importOriginal => ({ ...await importOriginal<typeof import('../../api/v2IntegerCatalog')>(), getIntegerRuntimeReady: vi.fn(), updateIntegerCatalogDevice: vi.fn() }))
vi.mock('../../api/v2DeviceInventory', async importOriginal => ({ ...await importOriginal<typeof import('../../api/v2DeviceInventory')>(), getIntegerInventoryDetail: vi.fn() }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: { siteId: '8', launchId: 'launch' } }) }))
vi.mock('element-plus', async importOriginal => ({ ...await importOriginal<typeof import('element-plus')>(), ElMessage: { success: vi.fn(), warning: vi.fn() } }))
const device = { device_id: '9007199254740993', name: '原AC', kind: 'ac', org_id: null, retired: false, primary_address: '192.0.2.1', backup_address: null }
const detail = { site_id: 8, launch_id: 'launch', device,
  addresses: { items: [{ address_id: '17', role: 'PRIMARY', address: '192.0.2.1' }], has_more: false, next_cursor: null },
  ports: { items: [], has_more: false, next_cursor: null }, fit_aps: { items: [], has_more: false, next_cursor: null }, controller_name: null,
} as InventoryDetail
const ready = { model: 'netconsole-v2-integer' as const, schema_version: 1 as const, status: 'ready' as const,
  profile: 'persistent-readonly' as const, site_id: 8, launch_id: 'launch', metadata_edit_enabled: true, write_enabled: false }
function render(reload = vi.fn().mockResolvedValue(true)) {
  return { reload, wrapper: mount(AcDeviceNameEditor, { props: { siteId: '8', launchId: 'launch', device, reload }, global: { stubs: {
    ElButton: { props: ['nativeType', 'disabled'], template: `<button :type="nativeType || 'button'" :disabled="disabled"><slot /></button>` },
    ElInput: { props: ['modelValue', 'disabled'], emits: ['update:modelValue'], template: `<input :value="modelValue" :disabled="disabled" @input="$emit('update:modelValue', $event.target.value)" />` },
  } } }) }
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(getIntegerRuntimeReady).mockResolvedValue(ready)
  vi.mocked(getIntegerInventoryDetail).mockResolvedValue(detail)
  vi.mocked(updateIntegerCatalogDevice).mockResolvedValue({ site_id: 8, launch_id: 'launch', device_id: device.device_id })
})
it('edits only the ordinary AC name with baseline and refreshes after verified readback', async () => {
  const { wrapper, reload } = render(); await flushPromises()
  await wrapper.get('button').trigger('click'); await flushPromises()
  await wrapper.get('input').setValue('新AC')
  vi.mocked(getIntegerInventoryDetail).mockResolvedValue({ ...detail, device: { ...device, name: '新AC' } })
  await wrapper.get('form').trigger('submit'); await flushPromises()
  expect(updateIntegerCatalogDevice).toHaveBeenCalledExactlyOnceWith('8', device.device_id, {
    name: '新AC', kind: 'ac', org_id: null, expected_name: '原AC', expected_kind: 'ac', expected_org_id: null })
  expect(reload).toHaveBeenCalledOnce()
  expect(ElMessage.success).toHaveBeenCalledOnce()
  expect(wrapper.find('form').exists()).toBe(false)
  wrapper.unmount()
})
it('refuses revoked permission at submission without a write or success', async () => {
  const { wrapper, reload } = render(); await flushPromises()
  await wrapper.get('button').trigger('click'); await flushPromises()
  await wrapper.get('input').setValue('新AC')
  vi.mocked(getIntegerRuntimeReady).mockResolvedValue({ ...ready, metadata_edit_enabled: false })
  await wrapper.get('form').trigger('submit'); await flushPromises()
  expect(updateIntegerCatalogDevice).not.toHaveBeenCalled()
  expect(ElMessage.success).not.toHaveBeenCalled()
  expect(reload).not.toHaveBeenCalled()
  expect(wrapper.get('[role=alert]').text()).toContain('未授权')
  wrapper.unmount()
})
it('never reports success when a receipt is followed by mismatched readback', async () => {
  const { wrapper, reload } = render(); await flushPromises()
  await wrapper.get('button').trigger('click'); await flushPromises()
  await wrapper.get('input').setValue('新AC')
  await wrapper.get('form').trigger('submit'); await flushPromises()
  expect(updateIntegerCatalogDevice).toHaveBeenCalledOnce()
  expect(ElMessage.success).not.toHaveBeenCalled()
  expect(reload).toHaveBeenCalledOnce()
  expect(wrapper.get('[role=alert]').text()).toContain('未确认')
  wrapper.unmount()
})
