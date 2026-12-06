import { describe, expect, it } from 'vitest'
import type { RailDesignStation } from '../../api/railApDesign'
import { applyStationPaste, prepareCurvePaste, prepareStationPaste } from './railApDesignWorkflow'

describe('AP design station paste', () => {
  const first: RailDesignStation = { id: 'existing', code: '001', name: '甲站', platform_length_m: 140, sequence: 1, station_uid: 'org-a' }
  it('preserves stable station IDs and exact left/right and zero shared chainage', () => {
    const draft = prepareStationPaste('001\t\t1\t\t0\t12.42\t12.425\n002\t乙站\t2\t正线站\t20', [first])
    expect(draft.issues).toEqual([])
    const result = applyStationPaste([first], draft.rows, () => 'new')
    expect(result).toEqual([
      { ...first, shared_center_m: 0, left_m: 12.42, right_m: 12.425 },
      expect.objectContaining({ id: 'new', code: '002', sequence: 2, name: '乙站', shared_center_m: 20 }),
    ])
    expect(first.shared_center_m).toBeUndefined()
  })

  it('identifies malformed and duplicate input rows without applying anything', () => {
    const result = prepareStationPaste('001\t甲站\t0\n001\t另一个\t2\n002\t\t3\n003\t丙站\t3\t\t无', [first])
    expect(result.rows).toEqual([])
    expect(result.issues).toEqual([
      { line: 1, reason: '顺序或工程里程无效' }, { line: 2, reason: '重复或缺少车站编号' },
      { line: 3, reason: '新增车站需要名称' }, { line: 4, reason: '顺序或工程里程无效' },
    ])
  })
})

describe('AP design curve paste', () => {
  it('accepts current curve rows without a curve number', () => {
    expect(prepareCurvePaste('12.125\t25.25\t300\t右偏\t14.3\t5\t原图').rows).toEqual([
      { start_m: 12.125, end_m: 25.25, radius_m: 300, curve_direction: 'right',
        length_m: 14.3, transition_length_m: 5, remark: '原图' },
    ])
  })
  it('preserves reported lengths, never derives a missing length, and reports malformed rows', () => {
    const result = prepareCurvePaste('曲一\t12.125\t25.25\t300\t右偏\t14.3\t原图\n曲二\t25.25\t40\t400\t左偏\n坏行\t0\t50\t-300')
    expect(result.issues).toEqual([3])
    expect(result.rows).toEqual([
      { code: '曲一', start_m: 12.125, end_m: 25.25, radius_m: 300, curve_direction: 'right', length_m: 14.3, remark: '原图' },
      expect.objectContaining({ code: '曲二', curve_direction: 'left', length_m: undefined }),
    ])
  })
})
