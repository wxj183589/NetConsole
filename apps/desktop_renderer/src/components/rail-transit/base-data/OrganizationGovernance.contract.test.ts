import { describe, expect, it } from 'vitest'

import nodeDialogSource from './OrganizationNodeDialog.vue?raw'
import assetDialogSource from './OrganizationAssetsDialog.vue?raw'
import apResourceSource from './InfrastructureApResourceView.vue?raw'
import treeSource from './InfrastructureTreeNode.vue?raw'
import workbenchSource from './InfrastructureWorkbench.vue?raw'
import apiSource from '../../../api/railInfrastructure.ts?raw'

describe('organization governance contracts', () => {
  it('keeps debugging in organization while collection stays in the existing device contract', () => {
    expect(nodeDialogSource).toContain('draft.debugging_status')
    expect(assetDialogSource).toContain('debugging_status: debuggingStatus.value || null')
    expect(assetDialogSource).toContain('add_projects: [], remove_projects: [], property_project_ids: []')
    expect(assetDialogSource).not.toContain('添加建设项目')
    expect(assetDialogSource).not.toContain('移除建设项目')
    expect(assetDialogSource).not.toContain('工程属性项目')
    expect(nodeDialogSource).not.toContain('collection_status')
    expect(assetDialogSource).not.toContain('collection_status')
  })

  it('supports all editable physical node kinds and node context menus', () => {
    for (const kind of ['station', 'depot', 'parking_yard', 'cocc', 'bocc']) {
      expect(nodeDialogSource).toContain(`kind: '${kind}'`)
    }
    expect(treeSource).toContain('@contextmenu.prevent')
    expect(treeSource).toContain("context: [event: MouseEvent")
  })

  it('uses one virtual AP resource projection with engineering-only columns and filters', () => {
    expect(apResourceSource).toContain('getInfrastructureApResources')
    expect(apResourceSource).toContain('全部车站')
    expect(apResourceSource).toContain('全部交换机')
    expect(apResourceSource).toContain('全部 AC')
    expect(apResourceSource).toContain('全部 AP 分组')
    expect(apResourceSource).not.toContain('最近 Mesh-Link')
    expect(apResourceSource).not.toContain('最近 Online MR')
  })

  it('explains depot deletion dependencies and supports remediation before physical deletion', () => {
    expect(workbenchSource).toContain('节点删除依赖预检')
    expect(workbenchSource).toContain("dependency.kind === 'device_station_field'")
    expect(workbenchSource).toContain('openDependencyArchive(item)')
    expect(workbenchSource).toContain('保存归属并重新预检')
    expect(workbenchSource).toContain('物理删除节点')
    expect(apiSource).toContain('/device-reassignment')
  })
})
