// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { clearSiteContext, markSiteContextSwitching, setActiveSiteContext } from '../../stores/siteContext'
import FitApMacPeriodEditor from './FitApMacPeriodEditor.vue'

const mocks = vi.hoisted(() => ({ request: vi.fn(), confirm: vi.fn(), scope: { siteId: '8', launchId: 'a'.repeat(32) } }))
vi.mock('../../api/client', () => ({ apiRequest: mocks.request }))
vi.mock('../../platform/runtime', () => ({ getRuntimeConfig: () => ({ hostType: 'electron', integerPersistentReadOnly: mocks.scope }) }))
vi.mock('../../components/feedback/useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))

const binding = { site_id: 8, launch_id: mocks.scope.launchId, fit_ap_id: 9, ac_id: 10, assignment_period: '0' }
const row = {
  period_id: '9007199254740993', vendor: 'H3C', mac: '021122334400', effective_from_ns: '100', effective_until_ns: null,
  evidence_reference: 'Fixture AP-01', close_evidence_reference: null,
}

beforeEach(() => {
  mocks.request.mockReset()
  mocks.confirm.mockReset()
  setActiveSiteContext({ siteId: '8', revision: mocks.scope.launchId, displayName: '测试局点' })
})
afterEach(() => clearSiteContext())

async function openEditor() {
  const emptyPage = { items: [], has_more: false, next_cursor: null }
  const editor = mount(FitApMacPeriodEditor, {
    props: {
      siteId: '8', launchId: mocks.scope.launchId,
      detail: {
        ...binding, device: { device_id: 9, name: 'Fixture AP', kind: 'fit_ap', org_id: null, retired: false },
        addresses: emptyPage, ports: emptyPage, fit_aps: emptyPage, controller_id: 10,
        controller_name: 'Fixture AC', controller_assignment_period: '0',
      },
    },
    global: { stubs: { ElButton: { props: ['disabled', 'nativeType'], template: '<button :type="nativeType" :disabled="disabled"><slot /></button>' } } },
  })
  expect(mocks.request).not.toHaveBeenCalled()
  await editor.get('button').trigger('click')
  await flushPromises()
  return editor
}

it('registers confirmed physical evidence and closes the exact saved integer period', async () => {
  mocks.confirm.mockResolvedValue(true)
  mocks.request.mockResolvedValueOnce({ ...binding, period: null }).mockResolvedValueOnce({ ...binding, period: row })
    .mockResolvedValueOnce({ ...binding, period: { ...row, effective_until_ns: '110', close_evidence_reference: 'Fixture removed' } })
  const editor = await openEditor()
  const [mac, vendor, evidence] = editor.findAll('input')
  await mac.setValue('02-11-22-33-44-00')
  await vendor.setValue('H3C')
  await evidence.setValue('Fixture AP-01')
  await editor.get('form').trigger('submit')
  await flushPromises()
  expect(mocks.request).toHaveBeenLastCalledWith(expect.stringContaining('/devices/9/fit-ap-mac-period?site_id=8'), {
    method: 'POST', body: '{"mac":"02-11-22-33-44-00","vendor":"H3C","evidence_reference":"Fixture AP-01"}', coalesce: false,
  })
  expect(editor.text()).toContain('021122334400')
  await editor.get('input').setValue('Fixture removed')
  await editor.get('form').trigger('submit')
  await flushPromises()
  expect(mocks.request).toHaveBeenLastCalledWith(expect.stringContaining('ac_id=10&assignment_period=0'), {
    method: 'PUT', body: '{"period_id":"9007199254740993","evidence_reference":"Fixture removed"}', coalesce: false,
  })
  expect(editor.text()).toContain('已结束当前有效期。')
  editor.unmount()
})

it('keeps an operation unsent when confirmation is canceled or the active site is switching', async () => {
  mocks.request.mockResolvedValueOnce({ ...binding, period: row })
  mocks.confirm.mockResolvedValueOnce(false).mockImplementationOnce(async () => {
    markSiteContextSwitching()
    return true
  })
  const editor = await openEditor()
  await editor.get('input').setValue('Fixture removed')
  await editor.get('form').trigger('submit')
  await flushPromises()
  expect(mocks.request).toHaveBeenCalledTimes(1)
  await editor.get('form').trigger('submit')
  await flushPromises()
  expect(mocks.request).toHaveBeenCalledTimes(1)
  expect(editor.find('form').exists()).toBe(false)
  editor.unmount()
})
