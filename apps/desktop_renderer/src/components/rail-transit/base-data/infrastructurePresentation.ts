import type { Infrastructure, InfrastructureDevice, InfrastructureNode } from '../../../api/railInfrastructure'

export function engineeringProjectName(id: string, name?: string | null): string {
  const title = name?.trim()
  if (!title || title === id || /^(?:phase\d+:[a-f0-9]+|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/i.test(title)) {
    return '未命名建设项目'
  }
  return title
}

export function uniqueDevices(devices: InfrastructureDevice[]): InfrastructureDevice[] {
  return [...new Map(devices.map(device => [device.device_uuid, device])).values()]
}

export function nodeLabel(node: InfrastructureNode): string {
  return [node.code, node.name].filter(Boolean).join(' ')
}

export function hierarchyGroups(snapshot: Infrastructure | undefined, search: string) {
  const nodes = snapshot?.nodes ?? []
  const query = search.trim().toLocaleLowerCase()
  const matches = (item: InfrastructureNode) => [nodeLabel(item), item.engineering_name || '', ...item.aliases.map(alias => alias.name), ...item.devices.map(device => device.name)].some(value => value.toLocaleLowerCase().includes(query))
  const select = (kinds: InfrastructureNode['kind'][]) => {
    const candidates = nodes.filter(item => kinds.includes(item.kind))
    const byParent = new Map<string, InfrastructureNode[]>()
    for (const item of candidates) {
      const parent = item.parent_uid || ''
      const children = byParent.get(parent) ?? []
      children.push(item)
      byParent.set(parent, children)
    }
    const result: { node: InfrastructureNode; depth: number }[] = []
    function append(parent: string, depth: number, ancestors: Set<string>) {
      for (const item of (byParent.get(parent) ?? []).sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0))) {
        if (ancestors.has(item.uid)) continue
        result.push({ node: item, depth })
        append(item.uid, depth + 1, new Set(ancestors).add(item.uid))
      }
    }
    append('', 0, new Set())
    const visible = result.filter(item => matches(item.node))
    return { items: visible.map(item => item.node), depth: new Map(visible.map(item => [item.node.uid, query ? 0 : item.depth])) }
  }
  return [
    { name: '控制中心', ...select(['cocc', 'bocc']) },
    { name: '正线车站', ...select(['station']) },
    { name: '站间区间', ...select(['section']) },
    { name: '车辆段', ...select(['depot']) },
    { name: '停车场', ...select(['parking_yard']) },
    { name: '车载设备', ...select(['train']) },
  ]
}

export function nodeFields(node: InfrastructureNode) {
  const fields: { label: string; value: string }[] = []
  const add = (label: string, value?: string | number | null) => {
    if (value !== undefined && value !== null && String(value).trim()) fields.push({ label, value: String(value) })
  }
  if (node.kind === 'train') {
    add('列车编号', node.code)
    for (const position of ['CT', 'CW']) {
      const mrs = uniqueDevices(node.devices).filter(device => device.role === `MR-${position}`)
      add(`MR-${position}`, mrs.length ? mrs.map(device => device.name).join('、') : '未配置')
    }
    add('当前关系', node.devices.some(device => ['MR-CT','MR-CW'].includes(device.role)) ? '已关联' : '未配置')
    return fields
  }
  if (node.kind === 'section') {
    const increasing = node.sections.find(section => section.direction_role === 'increasing')
    const decreasing = node.sections.find(section => section.direction_role === 'decreasing')
    add('稳定区间 ID', node.uid)
    add('小里程端', increasing?.start_station)
    add('大里程端', increasing?.end_station)
    add('上行', increasing ? `${increasing.start_station} → ${increasing.end_station}` : undefined)
    add('下行', decreasing ? `${decreasing.start_station} → ${decreasing.end_station}` : undefined)
    return fields
  }
  add(node.kind === 'station' ? '车站编号' : '编号', node.code)
  if (['cocc', 'bocc', 'depot', 'parking_yard'].includes(node.kind)) add('类型', ({ cocc:'COCC', bocc:'BOCC', depot:'车辆段', parking_yard:'停车场' } as Record<string,string>)[node.kind])
  if (node.kind === 'station') {
    add('工程名称', node.engineering_name || node.aliases.find(alias => alias.name_type === 'engineering' && !alias.valid_to)?.name || '')
    add('正式站名', node.formal_name || '待核实')
    add('历史名称', [...new Set(node.aliases.map(alias => alias.name))]
      .filter(name => name !== node.engineering_name && name !== node.formal_name).join('、'))
    add('核实来源', node.formal_name_source || '')
    add('车站状态', { operating: '已正式运营', construction: '建设中', trial: '试运行', accepted: '已工程验收',
      awaiting_opening: '待正式开通', planned: '规划中', unverified: '待核实' }[node.operational_status || 'unverified'])
    add('核实日期', node.verified_on || '')
    add('状态来源', node.status_source)
    if (node.center_mileage_m != null) add('中心里程', node.center_mileage_m + ' m')
  }
  add('建设项目', [...new Map(node.projects.map(project => [project.project_id, project])).values()].map(project => [project.stage, engineeringProjectName(project.project_id, project.name)].filter(Boolean).join(' ')).join('、'))
  add('建设阶段', ({ phase_1: '一期', phase_2: '二期', phase_3: '三期', other: '其他', unspecified: '未指定' } as Record<string, string>)[node.construction_stage || 'unspecified'])
  add('参与调试', ({ included: '是', excluded: '否', unspecified: '未指定' } as Record<string, string>)[node.debugging_status || 'unspecified'])
  add('备注', node.remark)
  if (['station','depot','parking_yard'].includes(node.kind)) {
    add('下属交换机', uniqueDevices(node.devices).filter(device => device.device_role === 'switch').length)
  }
  return fields
}
