// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { clearSiteContext, setActiveSiteContext, setSiteContextMode } from '../../stores/siteContext'

const m = vi.hoisted(() => ({ site: '8', launch: 'a'.repeat(32), api: vi.fn() }))
vi.mock('../../platform/runtime', () => ({
  getRuntimeConfig: () => ({
    hostType: 'electron', integerPersistentReadOnly: { siteId: m.site, launchId: m.launch },
    v2RuntimeCollectionOperations: ['config-snapshot'], v2ConfigBatch: false,
  }),
  onPlatformRuntimeStatusChanged: () => () => undefined,
  getPlatformAdapter: () => ({}),
}))
vi.mock('../../api/client', () => ({ apiRequest: m.api }))
vi.mock('../../components/config-diff/ConfigDiffViewer.vue', () => ({ default: { template: '<div />' } }))
import ConfigCollectionNativeWorkspace from './ConfigCollectionNativeWorkspace.vue'

afterEach(() => {
  setSiteContextMode('legacy'); clearSiteContext(); vi.clearAllMocks()
})

it.each(['', 'switch'])('keeps all 117 devices under applied search %j while a new search is still a draft, then resets pagination when applied', async initialSearch => {
  setSiteContextMode('v2-product')
  setActiveSiteContext({ site_id: m.site, display_name: '分页测试局点', revision: m.launch })
  const base = 9007199254740993n
  const devices = Array.from({ length: 117 }, (_, index) => ({
    device_id: String(base + BigInt(index)),
    name: ([0, 104, 114].includes(index) ? 'Needle' : 'Ordinary') + ' switch ' + (index + 1),
    kind: 'switch', org_id: null, retired: false, primary_address: '192.0.2.' + (index + 1), backup_address: null,
  }))
  m.api.mockReset().mockImplementation(async (path: string) => {
    const query = new URL(path, 'http://localhost').searchParams
    if (!path.includes('/catalog/devices?')) throw new Error('unexpected ' + path)
    const search = query.get('search') ?? ''
    const after = BigInt(query.get('after_id') ?? '0')
    const matches = devices.filter(row => row.name.includes(search) && BigInt(row.device_id) > after)
    const page = matches.slice(0, 100)
    return { site_id: m.site, launch_id: m.launch, items: page, has_more: matches.length > 100,
      next_cursor: matches.length > 100 ? page.at(-1)!.device_id : null }
  })
  const wrapper = mount(ConfigCollectionNativeWorkspace, { global: {
    directives: { loading: () => undefined },
    stubs: {
      NcDataTable: { props: ['data'], template: '<ul><li v-for="row in data" :key="row.device_id">{{row.name}}</li></ul>' },
      ElInput: { props: ['modelValue'], emits: ['update:modelValue'],
        template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />' },
      ElButton: { props: ['disabled'], emits: ['click'], template: '<button :disabled="disabled" @click="$emit(\'click\')"><slot /></button>' },
      ElSelect: true, ElOption: true, ElAlert: true, RouterLink: true,
    },
  } })
  const click = (text: string) => wrapper.findAll('button').find(button => button.text() === text)!.trigger('click')
  try {
    await flushPromises()
    if (initialSearch) {
      await wrapper.get('input').setValue(initialSearch)
      await click('筛选'); await flushPromises()
    }
    expect(wrapper.findAll('li')).toHaveLength(100)
    await wrapper.get('input').setValue('Needle')
    await click('加载更多设备'); await flushPromises()
    const second = new URL(m.api.mock.lastCall![0], 'http://localhost').searchParams
    expect(second.get('search')).toBe(initialSearch || null)
    expect(second.get('kind')).toBe('switch')
    expect(second.get('after_id')).toBe(devices[99]!.device_id)
    expect(wrapper.findAll('li')).toHaveLength(117)
    expect(wrapper.text()).toContain('Ordinary switch 117')

    await click('筛选'); await flushPromises()
    const filtered = new URL(m.api.mock.lastCall![0], 'http://localhost').searchParams
    expect(filtered.get('search')).toBe('Needle')
    expect(filtered.has('after_id')).toBe(false)
    expect(wrapper.findAll('li').map(row => row.text())).toEqual(['Needle switch 1', 'Needle switch 105', 'Needle switch 115'])
    expect(wrapper.text()).not.toContain('Ordinary switch')
    expect(wrapper.findAll('button').some(button => button.text() === '加载更多设备')).toBe(false)
  } finally { wrapper.unmount() }
})
