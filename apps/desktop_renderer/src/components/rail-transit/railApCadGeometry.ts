import type { RailDesignAxisProjection, RailDesignPoint } from '../../api/railApDesign'
import { engineeringX } from './railEngineeringCoordinates'

export type CadSide = 'left' | 'right'
export interface ActualCadMarker { id: string; side: CadSide; position: number; label: string; pointId?: string }
export interface CadPoint { point: RailDesignPoint; x: number; slot: number }

/** Both tracks use one metres-per-pixel scale. Label rows never alter engineering x. */
export function cadX(position: number, longest: number, width: number): number {
  return engineeringX(position, 0, Math.max(width - 240, 1) / Math.max(longest, 1), 120)
}

export function cadPoints(axis: RailDesignAxisProjection | undefined, source: readonly RailDesignPoint[],
  longest: number, width: number): CadPoint[] {
  if (!axis) return []
  const byId = new Map(source.map(point => [point.id, point]))
  const slots = [-Infinity, -Infinity, -Infinity, -Infinity]
  return [...axis.points].sort((a, b) => a.position_m - b.position_m).flatMap(row => {
    const point = byId.get(row.id)
    if (!point) return []
    const x = cadX(row.position_m, longest, width)
    let slot = slots.findIndex(previous => x - previous >= 68)
    if (slot < 0) slot = slots.indexOf(Math.min(...slots))
    slots[slot] = x
    return [{ point, x, slot }]
  })
}
