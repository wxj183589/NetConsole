// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import WirelessScanView from './WirelessScanView.vue'
const mocks=vi.hoisted(()=>({v2:true}))
vi.mock('../../router/v2ProductGuard',()=>({isV2ProductMode:()=>mocks.v2}))
vi.mock('../../stores/siteContext',()=>({siteContextMode:'legacy'}))
vi.mock('../../components/network-tools/WirelessScanPanel.vue',()=>({default:{template:'<p data-testid="legacy-wireless">legacy</p>'}}))
vi.mock('../../components/network-tools/NativeHostDiagnostic.vue',()=>({default:{props:{wirelessOnly:Boolean},template:'<p data-testid="native-wireless">{{wirelessOnly}}</p>'}}))
it('mounts only native wireless diagnostics for V2, preserving mature legacy route for V1',()=>{
  const native=mount(WirelessScanView)
  expect(native.get('[data-testid="native-wireless"]').text()).toBe('true')
  expect(native.find('[data-testid="legacy-wireless"]').exists()).toBe(false)
  native.unmount()
  mocks.v2=false
  const legacy=mount(WirelessScanView)
  expect(legacy.find('[data-testid="legacy-wireless"]').exists()).toBe(true)
  expect(legacy.find('[data-testid="native-wireless"]').exists()).toBe(false)
  legacy.unmount()
})
