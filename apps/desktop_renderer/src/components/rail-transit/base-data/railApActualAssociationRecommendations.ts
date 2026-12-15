import type { StationApResource } from '../../../api/railInfrastructure'
import type { PublishedDesignPoint } from '../../../api/railApDesignAssociation'

export type ActualAssociationRecommendationLevel = 'high' | 'medium' | 'low' | 'conflict'

export interface OddEvenDirectionRule {
  enabled: boolean
  odd: 'up' | 'down'
  even: 'up' | 'down'
}
export interface ActualAssociationRecommendation {
  point: PublishedDesignPoint
  score: number
  level: ActualAssociationRecommendationLevel
  evidence: string[]
  conflicts: string[]
}
function directionLabel(value: string): string {
  return value === 'up' ? '上行' : value === 'down' ? '下行' : value
}

export function readOddEvenDirectionRule(value?: string): OddEvenDirectionRule | undefined {
  const text = value || ''
  const direction = (parity: 'odd' | 'even'): 'up' | 'down' | undefined => {
    const pattern = parity === 'odd' ? '(?:单数|奇数|odd)' : '(?:双数|偶数|even)'
    const match = text.match(new RegExp(`${pattern}[^上行下行updown]{0,12}(上行|下行|up|down)`, 'i'))
    if (!match) return
    return match[1].toLocaleLowerCase() === 'down' || match[1] === '下行' ? 'down' : 'up'
  }
  const odd = direction('odd')
  const even = direction('even')
  return odd && even ? { enabled: true, odd, even } : undefined
}

function identityKey(value: string | null | undefined): string {
  return (value || '').trim().toLocaleUpperCase().replace(/[^0-9A-Z\u4E00-\u9FFF]/g, '')
}

function interfaceNumber(value: string | null | undefined): number | undefined {
  const match = (value || '').match(/(\d+)\s*$/)
  return match ? Number(match[1]) : undefined
}

function levelFor(score: number, conflicts: string[]): ActualAssociationRecommendationLevel {
  if (conflicts.length) return 'conflict'
  if (score >= 70) return 'high'
  if (score >= 40) return 'medium'
  return 'low'
}

function compareRecommendations(a: ActualAssociationRecommendation, b: ActualAssociationRecommendation): number {
  const rank = { high: 0, medium: 1, low: 2, conflict: 3 }
  return rank[a.level] - rank[b.level] || b.score - a.score || a.point.point.code.localeCompare(b.point.point.code)
}

export function recommendActualApAssociations(
  ap: StationApResource,
  points: PublishedDesignPoint[],
  stationUid: string,
  oddEvenRule?: OddEvenDirectionRule,
): ActualAssociationRecommendation[] {
  const actualDirection = ap.assignment?.direction
  const actualSection = ap.assignment?.section_uid
  const actualMileage = ap.mileage?.meters
  const port = interfaceNumber(ap.interface_name)
  const portDirection = oddEvenRule?.enabled && port != null ? port % 2 ? oddEvenRule.odd : oddEvenRule.even : undefined

  return points
    .filter(item => item.owner_station_uid === stationUid && item.point.active && Boolean(item.point.code?.trim())
      && (item.point.quantity ?? 1) === 1)
    .map(item => {
      let score = 0
      const evidence: string[] = []
      const conflicts: string[] = []
      const point = item.point

      if (identityKey(ap.ap_name) && identityKey(ap.ap_name) === identityKey(point.code)) {
        score += 35
        evidence.push('实际 AP 名称与设计点编号精确匹配（规范化）')
      }
      if (actualDirection && ['up', 'down'].includes(actualDirection) && ['up', 'down'].includes(point.direction)) {
        if (actualDirection === point.direction) {
          score += 20
          evidence.push(`工程方向一致：${directionLabel(point.direction)}`)
        } else {
          conflicts.push(`工程方向冲突：实际为${directionLabel(actualDirection)}，设计为${directionLabel(point.direction)}`)
        }
      }
      if (actualSection && point.interval_id) {
        if (actualSection === point.interval_id) {
          score += 20
          evidence.push('工程区间稳定标识一致')
        } else {
          conflicts.push('工程区间稳定标识不一致')
        }
      }
      if (actualMileage != null && point.mileage_m != null) {
        const distance = Math.abs(actualMileage - point.mileage_m)
        if (distance <= 10) score += 25
        else if (distance <= 50) score += 15
        else score += 5
        evidence.push(`公里标距离 ${Math.round(distance)} m`)
      }
      if (portDirection && ['up', 'down'].includes(point.direction)) {
        if (portDirection === point.direction) evidence.push(`端口单双号规则支持${directionLabel(portDirection)}`)
        else conflicts.push(`端口单双号规则与${directionLabel(point.direction)}不一致`)
      }
      if (item.association && item.association.ap_uuid !== ap.ap_uuid) {
        conflicts.push(`设计点已被另一台实际 AP 关联：${item.association.ap_uuid}`)
      } else if (item.association?.ap_uuid === ap.ap_uuid) {
        evidence.push('当前正式关联')
      }
      return { point: item, score, level: levelFor(score, conflicts), evidence, conflicts }
    })
    .sort(compareRecommendations)
}
