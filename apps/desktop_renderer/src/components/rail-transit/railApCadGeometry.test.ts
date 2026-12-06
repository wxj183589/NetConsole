import { describe, expect, it } from 'vitest'
import type { RailDesignAxisProjection, RailDesignPoint } from '../../api/railApDesign'
import { cadPoints, cadX } from './railApCadGeometry'

describe('CAD engineering coordinates', () => {
  it('uses the same metres-per-pixel scale for independent tracks and keeps dense labels on separate rows', () => {
    const points = [100, 110, 120, 130, 400].map((position, index) => ({
      id: `${index}`, code: `AP${index}`, side: 'left', mileage_m: position,
    })) as RailDesignPoint[]
    const axis = { length_m: 1000, points: points.map(point => ({ id: point.id, position_m: point.mileage_m! })) } as RailDesignAxisProjection
    const rendered = cadPoints(axis, points, 1200, 2400)
    expect(rendered.map(item => item.x)).toEqual(points.map(point => cadX(point.mileage_m!, 1200, 2400)))
    expect(rendered[0]?.x).toBeLessThan(rendered[1]!.x)
    expect(rendered.slice(0, 4).map(item => item.slot)).toEqual([0, 1, 2, 3])
    expect(cadX(100, 1200, 2400) - cadX(0, 1200, 2400)).toBeCloseTo(180)
  })
})
