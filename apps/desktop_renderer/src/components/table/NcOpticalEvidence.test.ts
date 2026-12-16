// @vitest-environment happy-dom
import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import NcOpticalEvidence from './NcOpticalEvidence.vue'

describe('NcOpticalEvidence', () => {
  it('renders the sample time as one-line business time while preserving the raw datetime', () => {
    const wrapper = mount(NcOpticalEvidence, {
      props: {
        evidence: {
          rx_power: '-12.50',
          status: 'normal',
          collected_at: '2026-12-09T01:02:03Z',
          freshness: 'fresh',
          collection_status: '',
          error: '',
        },
      },
    })

    const time = wrapper.get('time')
    expect(time.text()).toBe('2026-12-09 09:02:03')
    expect(time.attributes('datetime')).toBe('2026-12-09T01:02:03Z')
  })
})
