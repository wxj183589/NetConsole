import { describe, expect, it } from 'vitest'

import source from './AppLayout.vue?raw'

import status from './GlobalTaskStatusBar.vue?raw'

describe('App layout current site entry', () => {
  it('hosts one shared current-site indicator without crowding runtime status', () => {
    expect(source).toContain("import CurrentSiteIndicator from '../components/CurrentSiteIndicator.vue'")
    expect(source).toContain('<CurrentSiteIndicator />')
    expect(source.match(/<CurrentSiteIndicator /g)).toHaveLength(1)
    expect(source).toContain('<template #site><CurrentSiteIndicator /></template>')
    expect(status).toContain('class="status-data-root" :title="dataRoot"')
    expect(status).toContain('overflow: hidden; text-overflow: ellipsis')
  })
})
