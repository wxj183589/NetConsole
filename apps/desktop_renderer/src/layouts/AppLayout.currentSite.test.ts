import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import source from './AppLayout.vue?raw'
const styles = readFileSync(fileURLToPath(new URL('../styles/main.css', import.meta.url)), 'utf8')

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

  it('checks the active database automatically when the backend and site are ready', () => {
    expect(status).toContain('if (props.backendOnline && !props.v2Product) void checkDatabaseStatus()')
    expect(status).toContain('{ immediate: true }')
  })

  it('keeps teleported right drawers below the native title bar', () => {
    expect(styles).toContain('.el-drawer.nc-shell-safe-drawer.rtl')
    expect(styles).toContain('height: calc(100% - var(--nc-shell-header-height))')
  })
})
