import { describe, expect, it } from 'vitest'
import { compareInterfaces } from './interfaceSort'

describe('interfaceSort', () => {
  it('sorts physical ports naturally instead of lexically', () => {
    expect(['GE1/0/10', 'GE1/0/2', 'GE1/0/1', 'GE1/0/3'].sort(compareInterfaces)).toEqual([
      'GE1/0/1', 'GE1/0/2', 'GE1/0/3', 'GE1/0/10',
    ])
  })

  it('normalizes common H3C interface prefixes and keeps unknown ports last', () => {
    expect(['unknown-2', '', 'XGE1/0/1', 'GigabitEthernet1/0/2', 'GE1/0/1', 'Ten-GigabitEthernet1/0/2'].sort(compareInterfaces)).toEqual([
      'GE1/0/1', 'GigabitEthernet1/0/2', 'XGE1/0/1', 'Ten-GigabitEthernet1/0/2', 'unknown-2', '',
    ])
  })
})
