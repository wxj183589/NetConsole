// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { it,expect,vi } from 'vitest'
import TrafficEntry from './TrafficEntry.vue'
const mocks=vi.hoisted(()=>({v2:true}))
vi.mock('../../router/v2ProductGuard',()=>({isV2ProductMode:()=>mocks.v2}))
vi.mock('../../stores/siteContext',()=>({siteContextMode:'legacy'}))
vi.mock('./TrafficTestView.vue',()=>({default:{template:'<p data-testid="legacy-traffic">legacy</p>'}}))
vi.mock('../../components/network-tools/NativeHostDiagnostic.vue',()=>({default:{props:{trafficOnly:Boolean},template:'<p data-testid="native-traffic">{{trafficOnly}}</p>'}}))
it('mounts only native traffic diagnostics for V2, preserving mature legacy route for V1',()=>{
  const native=mount(TrafficEntry)
  expect(native.get('[data-testid="native-traffic"]').text()).toBe('true')
  expect(native.find('[data-testid="legacy-traffic"]').exists()).toBe(false)
  native.unmount()
  mocks.v2=false
  const legacy=mount(TrafficEntry)
  expect(legacy.find('[data-testid="legacy-traffic"]').exists()).toBe(true)
  expect(legacy.find('[data-testid="native-traffic"]').exists()).toBe(false)
  legacy.unmount()
})
